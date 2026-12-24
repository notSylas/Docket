//! Settling an import that was killed (`importer.recover_managed`) without starting Python, for the common case: the
//! files it left `PENDING` have no rows yet, so marking them `FAILED` is the whole repair. Anything that needs index
//! rows removed, a migration or a removal finished is answered `NeedsPython` before a row is changed.

use std::path::{Path, PathBuf};
use std::time::Duration;

use rusqlite::{Connection, OpenFlags, TransactionBehavior};

use super::locks::{self, LockError};

/// `INTERRUPTED_REASON`.
const INTERRUPTED: &str = "Import interrupted before this file finished";
const WRITER_WAIT: Duration = Duration::from_secs(5);

#[derive(Debug, PartialEq, Eq)]
pub enum Recovery {
    /// Nothing is left of the interrupted import; this many versions were marked failed.
    Settled(usize),
    /// An import or another writer is running; nothing was changed.
    Busy,
    /// The reason is a fixed code.
    NeedsPython(&'static str),
}

enum Stop {
    Answer(Recovery),
    Failed,
}

impl From<rusqlite::Error> for Stop {
    fn from(_: rusqlite::Error) -> Self {
        Stop::Failed
    }
}

impl From<std::io::Error> for Stop {
    fn from(_: std::io::Error) -> Self {
        Stop::Failed
    }
}

impl From<LockError> for Stop {
    fn from(error: LockError) -> Self {
        match error {
            LockError::Busy => Stop::Answer(Recovery::Busy),
            LockError::Replaced | LockError::Io(_) => Stop::Failed,
        }
    }
}

pub fn settle_interrupted(data_dir: &Path) -> Recovery {
    match settle(data_dir) {
        Ok(recovery) | Err(Stop::Answer(recovery)) => recovery,
        // Nothing was committed: every change is one transaction.
        Err(Stop::Failed) => Recovery::NeedsPython("error"),
    }
}

fn settle(data_dir: &Path) -> Result<Recovery, Stop> {
    if let Some(reason) = docket_knowledge::native_read_blocker(data_dir) {
        return Ok(Recovery::NeedsPython(reason));
    }
    // `Path` normalises as `pathlib` does, so stored paths compare the same way.
    let data_dir: PathBuf = data_dir.components().collect();
    let folder = data_dir.join("imports");
    let database = data_dir.join("docket.sqlite3");
    if !folder.is_dir() || !database.is_file() {
        return Ok(Recovery::NeedsPython("no_library"));
    }
    let _import = locks::import_lock(&folder)?;
    let mut connection = Connection::open_with_flags(
        &database,
        OpenFlags::SQLITE_OPEN_READ_WRITE | OpenFlags::SQLITE_OPEN_NO_MUTEX,
    )?;
    connection.busy_timeout(Duration::from_secs(15))?;
    connection.pragma_update(None, "foreign_keys", true)?;

    let source: Option<String> = {
        let mut statement = connection.prepare(
            "SELECT id, path FROM sources WHERE source_type = 'local_folder' AND status = 'ACTIVE'",
        )?;
        let rows = statement
            .query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)))?
            .collect::<Result<Vec<_>, _>>()?;
        rows.into_iter()
            .find(|(_, path)| Path::new(path) == folder)
            .map(|(id, _)| id)
    };
    // Spelled differently than here: let the code that stored it decide.
    let Some(source) = source else {
        return Ok(Recovery::NeedsPython("no_managed_source"));
    };
    remove_stale_copies(&folder)?;

    let prefix = format!("{}/", folder.to_string_lossy());
    let pending = |connection: &Connection| -> rusqlite::Result<Vec<String>> {
        let mut statement = connection.prepare(
            "SELECT id, file_path FROM evidence_versions WHERE source_id = ?1 AND status = 'PENDING'",
        )?;
        let rows = statement
            .query_map([&source], |r| {
                Ok((r.get::<_, String>(0)?, r.get::<_, Option<String>>(1)?))
            })?
            .collect::<Result<Vec<_>, _>>()?;
        Ok(rows
            .into_iter()
            .filter(|(_, path)| path.as_deref().is_some_and(|p| p.starts_with(&prefix)))
            .map(|(id, _)| id)
            .collect())
    };
    if pending(&connection)?.is_empty() {
        return Ok(Recovery::Settled(0));
    }

    let _writer = locks::writer_lock(&data_dir, "settling an interrupted import", WRITER_WAIT)?;
    let transaction = connection.transaction_with_behavior(TransactionBehavior::Immediate)?;
    let versions = pending(&transaction)?;
    for version in &versions {
        let partly_indexed: bool = transaction.query_row(
            "SELECT EXISTS(SELECT 1 FROM chunks WHERE evidence_version_id = ?1) \
             OR EXISTS(SELECT 1 FROM evidence_units WHERE evidence_version_id = ?1) \
             OR EXISTS(SELECT 1 FROM documents WHERE evidence_version_id = ?1)",
            [version],
            |r| r.get(0),
        )?;
        if partly_indexed {
            return Ok(Recovery::NeedsPython("partly_indexed"));
        }
        transaction.execute(
            "UPDATE evidence_versions SET status = 'FAILED', failure_reason = ?2 WHERE id = ?1",
            [version.as_str(), INTERRUPTED],
        )?;
    }
    transaction.commit()?;
    Ok(Recovery::Settled(versions.len()))
}

/// Half-written copies of a killed import. A link is removed, never its target.
fn remove_stale_copies(folder: &Path) -> std::io::Result<()> {
    for entry in std::fs::read_dir(folder)? {
        let entry = entry?;
        let name = entry.file_name().to_string_lossy().into_owned();
        if name.starts_with(".import-") && name.ends_with(".tmp") {
            let _ = std::fs::remove_file(entry.path());
        }
    }
    Ok(())
}
