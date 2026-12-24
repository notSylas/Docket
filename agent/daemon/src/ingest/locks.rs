//! The two advisory locks a library write holds, with the same files and `flock` semantics as the Python package:
//! `imports/.import.lock` (one importer at a time) and `library-writer.lock` (one writer per data directory,
//! `core/writer_lock.py`). Both files are permanent; closing the descriptor releases the lock.

use std::fs::{File, OpenOptions};
use std::io::{self, Write};
use std::os::fd::AsRawFd;
use std::os::unix::fs::{MetadataExt, OpenOptionsExt};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant, SystemTime};

const IMPORT_LOCK: &str = ".import.lock";
const WRITER_LOCK: &str = "library-writer.lock";

#[derive(Debug)]
pub enum LockError {
    /// Another process holds it.
    Busy,
    /// The data directory was replaced (restored) while waiting.
    Replaced,
    Io(io::Error),
}

impl From<io::Error> for LockError {
    fn from(error: io::Error) -> Self {
        LockError::Io(error)
    }
}

fn try_lock(file: &File) -> io::Result<bool> {
    // SAFETY: flock(2) on a descriptor this process owns.
    if unsafe { libc::flock(file.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) } == 0 {
        return Ok(true);
    }
    let error = io::Error::last_os_error();
    match error.kind() {
        io::ErrorKind::WouldBlock => Ok(false),
        _ => Err(error),
    }
}

/// Held until dropped.
#[derive(Debug)]
pub struct ImportLock {
    _file: File,
}

/// Never waits: a running import means there is nothing to do.
pub fn import_lock(folder: &Path) -> Result<ImportLock, LockError> {
    let file = OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .mode(0o600)
        .custom_flags(libc::O_NOFOLLOW)
        .open(folder.join(IMPORT_LOCK))?;
    if !try_lock(&file)? {
        return Err(LockError::Busy);
    }
    Ok(ImportLock { _file: file })
}

/// Held until dropped; the owner note in the file is cleared first, while the lock is still held.
#[derive(Debug)]
pub struct WriterLock {
    file: File,
}

impl Drop for WriterLock {
    fn drop(&mut self) {
        let _ = self.file.set_len(0);
    }
}

fn identity(directory: &Path) -> io::Result<(u64, u64)> {
    std::fs::metadata(directory).map(|m| (m.dev(), m.ino()))
}

/// Wait at most `timeout` to become the library's one writer. `operation` is what another window shows.
pub fn writer_lock(
    data_dir: &Path,
    operation: &str,
    timeout: Duration,
) -> Result<WriterLock, LockError> {
    let directory: PathBuf = data_dir.canonicalize()?;
    let before = identity(&directory)?;
    let mut file = OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .mode(0o600)
        .open(directory.join(WRITER_LOCK))?;
    let deadline = Instant::now() + timeout;
    while !try_lock(&file)? {
        if Instant::now() >= deadline {
            return Err(LockError::Busy);
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    if identity(&directory)? != before {
        return Err(LockError::Replaced);
    }
    let owner = serde_json::json!({
        "pid": std::process::id(),
        "started_at": utc_now(),
        "operation": operation,
    });
    file.set_len(0)?;
    file.write_all(owner.to_string().as_bytes())?;
    Ok(WriterLock { file })
}

/// ISO 8601 in UTC, to the second.
fn utc_now() -> String {
    let seconds = SystemTime::now()
        .duration_since(SystemTime::UNIX_EPOCH)
        .map_or(0, |d| d.as_secs() as i64);
    let (days, rest) = (seconds.div_euclid(86_400), seconds.rem_euclid(86_400));
    // Days since 1970-01-01 to a civil date (Howard Hinnant's algorithm).
    let z = days + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = doy - (153 * mp + 2) / 5 + 1;
    let month = if mp < 10 { mp + 3 } else { mp - 9 };
    let year = yoe + era * 400 + i64::from(month <= 2);
    format!(
        "{year:04}-{month:02}-{day:02}T{:02}:{:02}:{:02}+00:00",
        rest / 3600,
        rest % 3600 / 60,
        rest % 60
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_second_writer_waits_then_gives_up_and_the_note_is_cleared() {
        let dir = tempfile::tempdir().unwrap();
        let note = dir.path().join(WRITER_LOCK);
        let held = writer_lock(dir.path(), "testing", Duration::ZERO).unwrap();
        assert!(std::fs::read_to_string(&note).unwrap().contains("testing"));
        assert!(matches!(
            writer_lock(dir.path(), "other", Duration::from_millis(60)),
            Err(LockError::Busy)
        ));
        drop(held);
        assert_eq!(std::fs::read_to_string(&note).unwrap(), "");
        writer_lock(dir.path(), "other", Duration::ZERO).unwrap();
        let import = import_lock(dir.path()).unwrap();
        assert!(matches!(import_lock(dir.path()), Err(LockError::Busy)));
        drop(import);
    }
}
