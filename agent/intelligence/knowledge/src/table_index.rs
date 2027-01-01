//! Which tables each version's structure record holds, remembered while the record file is unchanged, so that a question
//! does not parse every stored record to list the tables and again to find the one it reads. Eligibility and the
//! version's identity are still read from the database on every call.

use docket_platform::fsx;
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, LazyLock, Mutex, PoisonError};

use docket_core::query::TableInfo;
use rusqlite::Connection;

use crate::storage::{storage, Result};
use crate::tables;

#[derive(PartialEq, Eq)]
struct Stamp {
    content_hash: String,
    source_id: String,
    inode: u64,
    bytes: u64,
    modified: Option<std::time::SystemTime>,
}

const REMEMBERED: usize = 16_384;
struct Entry {
    stamp: Stamp,
    tables: Arc<Vec<TableInfo>>,
    used: u64,
}
type Index = HashMap<PathBuf, Entry>;
static INDEX: LazyLock<Mutex<Index>> = LazyLock::new(Mutex::default);
static CLOCK: AtomicU64 = AtomicU64::new(0);

fn stamp(identity: Option<(String, String)>, path: &Path) -> Option<Stamp> {
    let file = std::fs::metadata(path).ok();
    identity
        .zip(file)
        .map(|((content_hash, source_id), file)| Stamp {
            content_hash,
            source_id,
            inode: fsx::path_identity(path).map_or(0, |id| id.ino),
            bytes: file.len(),
            modified: file.modified().ok(),
        })
}

/// Room for one more: the longest unused quarter goes, never everything, so a library larger than the cache does not
/// flush it on every pass.
fn make_room(index: &mut Index, capacity: usize) {
    if index.len() < capacity {
        return;
    }
    let mut used: Vec<u64> = index.values().map(|e| e.used).collect();
    used.sort_unstable();
    let oldest_kept = used[(capacity / 4).min(used.len() - 1)];
    index.retain(|_, e| e.used > oldest_kept);
}

fn index() -> std::sync::MutexGuard<'static, Index> {
    INDEX.lock().unwrap_or_else(PoisonError::into_inner)
}

fn listed_with(
    connection: &Connection,
    data_dir: &Path,
    version: &str,
    identity: Option<(String, String)>,
) -> Result<Arc<Vec<TableInfo>>> {
    let path = tables::record_path(data_dir, version);
    let Some(now) = stamp(identity, &path) else {
        return Ok(Arc::default());
    };
    let used = CLOCK.fetch_add(1, Ordering::Relaxed);
    if let Some(entry) = index().get_mut(&path) {
        if entry.stamp == now {
            entry.used = used;
            return Ok(entry.tables.clone());
        }
    }
    let found = Arc::new(match tables::record(connection, data_dir, version)? {
        Some(record) => tables::infos(&record, version)?,
        None => vec![],
    });
    let mut index = index();
    make_room(&mut index, REMEMBERED);
    index.insert(
        path,
        Entry {
            stamp: now,
            tables: found.clone(),
            used,
        },
    );
    Ok(found)
}

fn identities(
    connection: &Connection,
    versions: &[&str],
) -> Result<HashMap<String, (String, String)>> {
    let mut statement = connection
        .prepare_cached(
            "SELECT id, content_hash, source_id FROM evidence_versions \
             WHERE id IN (SELECT value FROM json_each(?1))",
        )
        .map_err(storage)?;
    let wanted = serde_json::to_string(versions).map_err(storage)?;
    let rows = statement
        .query_map([wanted], |r| Ok((r.get(0)?, (r.get(1)?, r.get(2)?))))
        .map_err(storage)?;
    rows.collect::<std::result::Result<_, _>>().map_err(storage)
}

/// The tables of one version the caller has already found eligible; none when it has no matching record.
pub(crate) fn listed(
    connection: &Connection,
    data_dir: &Path,
    version: &str,
) -> Result<Arc<Vec<TableInfo>>> {
    let identity = identities(connection, &[version])?.remove(version);
    listed_with(connection, data_dir, version, identity)
}

/// [`listed`] for several versions with one query for their identities.
pub(crate) fn listed_all(
    connection: &Connection,
    data_dir: &Path,
    versions: &[&str],
) -> Result<Vec<Arc<Vec<TableInfo>>>> {
    let mut identities = identities(connection, versions)?;
    versions
        .iter()
        .map(|v| listed_with(connection, data_dir, v, identities.remove(*v)))
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_full_cache_drops_the_longest_unused_and_keeps_the_rest() {
        let entry = |used| Entry {
            stamp: Stamp {
                content_hash: String::new(),
                source_id: String::new(),
                inode: 0,
                bytes: 0,
                modified: None,
            },
            tables: Arc::default(),
            used,
        };
        let mut index: Index = (0..8u64)
            .map(|i| (PathBuf::from(i.to_string()), entry(i)))
            .collect();
        make_room(&mut index, 8);
        assert_eq!(index.len(), 5);
        assert!(!index.contains_key(Path::new("0")) && index.contains_key(Path::new("7")));
        make_room(&mut index, 8);
        assert_eq!(index.len(), 5);
    }

    #[test]
    fn a_rewritten_record_or_another_content_is_read_again() {
        let data = std::env::temp_dir().join(format!("table-index-{}", std::process::id()));
        let path = tables::record_path(&data, "v1");
        let folder = path.parent().unwrap_or(&data);
        std::fs::create_dir_all(folder).unwrap();
        let connection = Connection::open_in_memory().unwrap();
        connection
            .execute_batch(
                "CREATE TABLE evidence_versions (id TEXT, content_hash TEXT, source_id TEXT);
                 INSERT INTO evidence_versions VALUES ('v1', 'h', 's');",
            )
            .unwrap();
        let write = |table: &str| {
            let record = serde_json::json!({
                "schema": "docket.structure",
                "identity": {"content_hash": "h", "source_id": "s", "file_name": "a.csv"},
                "tables": [{"id": table, "columns": [], "rows": []}],
            });
            std::fs::write(&path, record.to_string()).unwrap();
        };
        let ids = || {
            let found = listed(&connection, &data, "v1").unwrap();
            found.iter().map(|t| t.table_id.clone()).collect::<Vec<_>>()
        };
        write("first");
        assert_eq!(ids(), ["first"]);
        assert_eq!(ids(), ["first"]);
        write("second one");
        assert_eq!(ids(), ["second one"]);
        connection
            .execute("UPDATE evidence_versions SET content_hash = 'other'", [])
            .unwrap();
        assert!(ids().is_empty());
        std::fs::remove_dir_all(&data).unwrap();
    }
}
