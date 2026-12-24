//! Opening the database read-only, and turning storage failures into contract errors.

use std::path::Path;
use std::time::Duration;

use docket_core::query::QueryError;
use rusqlite::{Connection, OpenFlags};

pub(crate) type Result<T> = std::result::Result<T, QueryError>;

/// The message is for logs; it names the failing step, never document content.
pub(crate) fn storage(error: impl std::fmt::Display) -> QueryError {
    QueryError::Storage(error.to_string())
}

/// A fresh read-only connection, so every read sees what Python has committed and nothing can be written.
pub(crate) fn connect(database: &Path) -> Result<Connection> {
    let connection = Connection::open_with_flags(
        database,
        OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX,
    )
    .map_err(storage)?;
    connection
        .busy_timeout(Duration::from_millis(15_000))
        .map_err(storage)?;
    connection
        .pragma_update(None, "query_only", true)
        .map_err(storage)?;
    Ok(connection)
}

/// `?,?,?` for an `IN` list of `count` values.
pub(crate) fn placeholders(count: usize) -> String {
    vec!["?"; count].join(",")
}
