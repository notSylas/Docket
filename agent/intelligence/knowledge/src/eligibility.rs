//! Which evidence versions may be read at all. Every read path starts here.
//!
//! A version is servable when its source is ACTIVE and it is READY or TEXT_READY (keyword search, passages, tables,
//! scopes); vector search serves READY only. A document whose removal Python has started but not finished (a journal
//! under `removals/`) is excluded here: Python completes such a removal before answering, which this read-only layer
//! cannot do.

use std::collections::{BTreeSet, HashSet};
use std::path::Path;

use rusqlite::Connection;
use sha2::{Digest, Sha256};

use crate::paths::normpath;
use crate::storage::{storage, Result};

pub(crate) struct Version {
    pub id: String,
    pub source_id: String,
    /// The version's own file, else the source path.
    pub path: String,
    pub ready: bool,
}

#[derive(Default)]
pub(crate) struct Eligible {
    /// Ordered by version id, as the Python eligibility query is.
    pub versions: Vec<Version>,
    /// A pending removal took something out, so queries must be narrowed explicitly.
    pub filtered: bool,
}

impl Eligible {
    pub fn servable(&self) -> BTreeSet<&str> {
        self.versions.iter().map(|v| v.id.as_str()).collect()
    }

    pub fn ready(&self) -> BTreeSet<&str> {
        self.versions
            .iter()
            .filter(|v| v.ready)
            .map(|v| v.id.as_str())
            .collect()
    }
}

/// `doc_` + 32 hex of sha256 over the source id, NUL, and the normalized path.
pub fn document_id(source_id: &str, path: &str) -> String {
    let digest = Sha256::digest(format!("{source_id}\0{}", normpath(path)).as_bytes());
    let hex: String = digest.iter().take(16).map(|b| format!("{b:02x}")).collect();
    format!("doc_{hex}")
}

struct Removal {
    source_id: String,
    path: String,
    version_ids: HashSet<String>,
}

/// Unreadable journals refuse the read: what they were removing is unknown.
fn pending_removals(data_dir: &Path) -> Result<Vec<Removal>> {
    let folder = data_dir.join("removals");
    let entries = match std::fs::read_dir(&folder) {
        Ok(entries) => entries,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(Vec::new()),
        Err(e) => return Err(storage(format!("removal journals: {e}"))),
    };
    let mut removals = Vec::new();
    for entry in entries {
        let entry = entry.map_err(storage)?;
        let name = entry.file_name().to_string_lossy().into_owned();
        if !(name.starts_with("doc_") && name.ends_with(".json")) {
            continue;
        }
        let text = match std::fs::read_to_string(entry.path()) {
            Ok(text) => text,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => continue,
            Err(e) => return Err(storage(format!("removal journal: {e}"))),
        };
        let value: serde_json::Value =
            serde_json::from_str(&text).map_err(|_| storage("a removal journal is unreadable"))?;
        let (Some(source_id), Some(path)) = (value["source_id"].as_str(), value["path"].as_str())
        else {
            return Err(storage("a removal journal is incomplete"));
        };
        let version_ids = value["version_ids"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(|v| v.as_str().map(str::to_string))
            .collect();
        removals.push(Removal {
            source_id: source_id.to_string(),
            path: normpath(path),
            version_ids,
        });
    }
    Ok(removals)
}

fn removed(removals: &[Removal], version_id: &str, source_id: &str, path: &str) -> bool {
    removals.iter().any(|r| {
        r.version_ids.contains(version_id) || (r.source_id == source_id && r.path == normpath(path))
    })
}

pub(crate) fn eligible(connection: &Connection, data_dir: &Path) -> Result<Eligible> {
    // Journals first: one written after this read is followed by a commit that SQLite shows to later statements.
    let removals = pending_removals(data_dir)?;
    let mut statement = connection
        .prepare(
            "SELECT v.id, v.file_path, s.path, s.id, v.status FROM evidence_versions v \
             JOIN sources s ON s.id = v.source_id \
             WHERE s.status = 'ACTIVE' AND v.status IN ('READY', 'TEXT_READY') ORDER BY v.id",
        )
        .map_err(storage)?;
    let rows = statement
        .query_map([], |row| {
            let file: Option<String> = row.get(1)?;
            let source_path: String = row.get(2)?;
            Ok(Version {
                id: row.get(0)?,
                source_id: row.get(3)?,
                path: file.filter(|f| !f.is_empty()).unwrap_or(source_path),
                ready: row.get::<_, String>(4)? == "READY",
            })
        })
        .map_err(storage)?;
    let mut found = Eligible::default();
    for row in rows {
        let version = row.map_err(storage)?;
        if removed(&removals, &version.id, &version.source_id, &version.path) {
            found.filtered = true;
        } else {
            found.versions.push(version);
        }
    }
    Ok(found)
}
