//! The library's one-writer lock, shared with `core/writer_lock.py`: an exclusive `flock` on the permanent file
//! `library-writer.lock`. The file is never unlinked; its JSON only says who holds it.

use docket_platform::{fsx, lock};
use std::fs::{File, OpenOptions};
use std::io::Write;
use std::path::Path;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use crate::storage::{storage, Result};

const LOCK_FILENAME: &str = "library-writer.lock";
/// Python's default wait.
pub const WRITER_WAIT: Duration = Duration::from_secs(5);

/// Held until dropped.
#[derive(Debug)]
pub struct WriterGuard {
    file: File,
}

impl Drop for WriterGuard {
    fn drop(&mut self) {
        // Cleared while the lock is still owned; closing the file then releases it.
        let _ = self.file.set_len(0);
    }
}

fn identity(data_dir: &Path) -> Result<fsx::FileId> {
    // The folder the path leads to, so resolve a link first.
    fsx::path_identity(&std::fs::canonicalize(data_dir).map_err(storage)?).map_err(storage)
}

/// ISO 8601 in UTC, as `datetime.isoformat` prints it.
pub(crate) fn utc_now() -> String {
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default();
    let (seconds, micros) = (now.as_secs(), now.subsec_micros());
    // Civil date from days since 1970 (H. Hinnant's algorithm).
    let z = (seconds / 86_400) as i64 + 719_468;
    let era = z / 146_097;
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = doy - (153 * mp + 2) / 5 + 1;
    let month = if mp < 10 { mp + 3 } else { mp - 9 };
    let year = yoe + era * 400 + i64::from(month <= 2);
    let t = seconds % 86_400;
    format!(
        "{year:04}-{month:02}-{day:02}T{:02}:{:02}:{:02}.{micros:06}+00:00",
        t / 3600,
        t % 3600 / 60,
        t % 60
    )
}

/// The writer lock of an existing library; `None` when another writer still holds it after `wait`. Not re-entrant:
/// a second call in the same process waits like any other writer.
pub fn lock_library(
    data_dir: &Path,
    operation: &str,
    wait: Duration,
) -> Result<Option<WriterGuard>> {
    let before = identity(data_dir)?;
    let mut file = fsx::mode(
        OpenOptions::new()
            .read(true)
            .write(true)
            .create(true)
            .truncate(false),
        0o600,
    )
    .open(data_dir.join(LOCK_FILENAME))
    .map_err(storage)?;
    let deadline = Instant::now() + wait;
    loop {
        match lock::try_exclusive(&file) {
            Ok(true) => break,
            Ok(false) => {
                let left = deadline.saturating_duration_since(Instant::now());
                if left.is_zero() {
                    return Ok(None);
                }
                std::thread::sleep(left.min(Duration::from_millis(50)));
            }
            Err(e) => return Err(storage(e)),
        }
    }
    // A restore swaps the folder: the lock just taken would guard the retained old library.
    if identity(data_dir)? != before {
        return Err(storage("the library was replaced while waiting for it"));
    }
    let owner = serde_json::json!({
        "pid": std::process::id(), "started_at": utc_now(), "operation": operation,
    });
    file.set_len(0).map_err(storage)?;
    file.write_all(owner.to_string().as_bytes())
        .map_err(storage)?;
    Ok(Some(WriterGuard { file }))
}
