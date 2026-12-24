//! Whether the library needs Python before it can be left alone: a schema to migrate, an interrupted removal to finish
//! or an interrupted import to settle. Every doubt answers yes: a missed case would leave a half-written library.

use std::path::Path;

use crate::storage::connect;

/// The Alembic revision this build reads (held equal to the migrations folder by a test).
pub(crate) const SCHEMA_HEAD: &str = "f6c9e3a18f47";

/// An interrupted document removal (`removals/doc_*.json`), which `finish_removals` or the worker completes.
fn pending_removal(data_dir: &Path) -> bool {
    match std::fs::read_dir(data_dir.join("removals")) {
        Err(e) => e.kind() != std::io::ErrorKind::NotFound,
        Ok(mut entries) => entries.any(|entry| {
            entry.map_or(true, |e| {
                let name = e.file_name().to_string_lossy().into_owned();
                name.starts_with("doc_") && name.ends_with(".json")
            })
        }),
    }
}

pub(crate) fn schema_is_current(database: &Path) -> bool {
    let revision = connect(database).ok().and_then(|connection| {
        connection
            .query_row("SELECT version_num FROM alembic_version", [], |r| {
                r.get::<_, String>(0)
            })
            .ok()
    });
    revision.as_deref() == Some(SCHEMA_HEAD)
}

/// Why a native read must be left to the Python worker, which migrates and finishes removals when it starts.
pub fn native_read_blocker(data_dir: &Path) -> Option<&'static str> {
    if pending_removal(data_dir) {
        return Some("pending_removal");
    }
    let database = data_dir.join("docket.sqlite3");
    // No database: nothing is indexed, and an empty listing is exact.
    if database.exists() && !schema_is_current(&database) {
        return Some("schema");
    }
    None
}

/// What `import-run --recover-only` would have to do, or `None` when it would change nothing.
pub fn recovery_needed(data_dir: &Path) -> Option<&'static str> {
    if let Some(reason) = native_read_blocker(data_dir) {
        return Some(reason);
    }
    let imports = data_dir.join("imports");
    let entries = match std::fs::read_dir(&imports) {
        Ok(entries) => entries,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return None,
        // Not a directory: Python does nothing either.
        Err(_) if imports.is_file() => return None,
        Err(_) => return Some("unreadable"),
    };
    for entry in entries {
        let Ok(entry) = entry else {
            return Some("unreadable");
        };
        let name = entry.file_name().to_string_lossy().into_owned();
        if name.starts_with(".import-") && name.ends_with(".tmp") {
            return Some("stale_copy");
        }
    }
    let database = data_dir.join("docket.sqlite3");
    if !database.exists() {
        return Some("no_database");
    }
    // Wider than the backend's own filter (the managed folder of an active source), never narrower.
    let pending = connect(&database).ok().and_then(|connection| {
        connection
            .query_row(
                "SELECT EXISTS(SELECT 1 FROM evidence_versions WHERE status = 'PENDING' AND file_path LIKE '%imports/%')",
                [],
                |r| r.get::<_, bool>(0),
            )
            .ok()
    });
    match pending {
        Some(false) => None,
        Some(true) => Some("pending_import"),
        None => Some("unreadable"),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_schema_head_is_the_newest_migration() {
        let folder = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("../../python/src/docket/core/db/migrations/versions");
        let mut revisions = Vec::new();
        let mut parents = Vec::new();
        for entry in std::fs::read_dir(folder).expect("migrations") {
            let path = entry.expect("entry").path();
            if path.extension().is_none_or(|e| e != "py") {
                continue;
            }
            for line in std::fs::read_to_string(path).expect("migration").lines() {
                let value = || line.split('"').nth(1).map(str::to_string);
                if line.starts_with("revision") {
                    revisions.extend(value());
                } else if line.starts_with("down_revision") {
                    parents.extend(value());
                }
            }
        }
        revisions.retain(|r| !parents.contains(r));
        assert_eq!(revisions, [SCHEMA_HEAD]);
    }
}
