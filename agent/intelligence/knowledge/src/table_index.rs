//! Which tables each version's structure record holds, remembered while the record file is unchanged, so that a question
//! does not parse every stored record to list the tables and again to find the one it reads. Eligibility and the
//! version's identity are still read from the database on every call.

use std::collections::HashMap;
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use std::sync::{Arc, LazyLock, Mutex, PoisonError};

use docket_core::query::TableInfo;
use rusqlite::{Connection, OptionalExtension};

use crate::storage::{storage, Result};
use crate::tables;

#[derive(PartialEq, Eq)]
struct Stamp {
    content_hash: String,
    source_id: String,
    inode: u64,
    bytes: u64,
    modified: (i64, i64),
}

const REMEMBERED: usize = 4096;
type Index = HashMap<PathBuf, (Stamp, Arc<Vec<TableInfo>>)>;
static INDEX: LazyLock<Mutex<Index>> = LazyLock::new(Mutex::default);

fn stamp(connection: &Connection, path: &Path, version: &str) -> Result<Option<Stamp>> {
    let identity: Option<(String, String)> = connection
        .query_row(
            "SELECT content_hash, source_id FROM evidence_versions WHERE id = ?1",
            [version],
            |r| Ok((r.get(0)?, r.get(1)?)),
        )
        .optional()
        .map_err(storage)?;
    let file = std::fs::metadata(path).ok();
    Ok(identity
        .zip(file)
        .map(|((content_hash, source_id), file)| Stamp {
            content_hash,
            source_id,
            inode: file.ino(),
            bytes: file.len(),
            modified: (file.mtime(), file.mtime_nsec()),
        }))
}

/// The tables of one version the caller has already found eligible; none when it has no matching record.
pub(crate) fn listed(
    connection: &Connection,
    data_dir: &Path,
    version: &str,
) -> Result<Arc<Vec<TableInfo>>> {
    let path = tables::record_path(data_dir, version);
    let Some(now) = stamp(connection, &path, version)? else {
        return Ok(Arc::default());
    };
    let index = || INDEX.lock().unwrap_or_else(PoisonError::into_inner);
    if let Some((then, found)) = index().get(&path) {
        if *then == now {
            return Ok(found.clone());
        }
    }
    let found = Arc::new(match tables::record(connection, data_dir, version)? {
        Some(record) => tables::infos(&record, version)?,
        None => vec![],
    });
    let mut index = index();
    if index.len() >= REMEMBERED {
        index.clear();
    }
    index.insert(path, (now, found.clone()));
    Ok(found)
}

#[cfg(test)]
mod tests {
    use super::*;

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
