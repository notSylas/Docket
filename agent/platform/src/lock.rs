//! Advisory whole-file locks shared between Docket's processes.
//!
//! Unix uses `flock`. Windows locks are mandatory, and the lock files hold text that other processes read, so exactly one
//! byte far past the end is locked. The Python side (`docket.core.platform`) locks the same byte.
use std::fs::File;
use std::io;

/// Where the single locked byte is on Windows.
pub const WINDOWS_LOCK_OFFSET: u64 = 1 << 32;

#[cfg(unix)]
fn flock(file: &File, operation: i32) -> io::Result<()> {
    use std::os::fd::AsRawFd;
    loop {
        // SAFETY: an open descriptor; flock touches no memory.
        if unsafe { libc::flock(file.as_raw_fd(), operation) } == 0 {
            return Ok(());
        }
        let error = io::Error::last_os_error();
        if error.kind() != io::ErrorKind::Interrupted {
            return Err(error);
        }
    }
}

#[cfg(windows)]
fn lock(file: &File, flags: u32) -> io::Result<()> {
    use std::os::windows::io::AsRawHandle;
    use windows_sys::Win32::Storage::FileSystem::LockFileEx;
    // SAFETY: an open handle and a zeroed OVERLAPPED that carries the offset; the handle is synchronous, so the call
    // returns only when done.
    unsafe {
        let mut overlapped: windows_sys::Win32::System::IO::OVERLAPPED = std::mem::zeroed();
        overlapped.Anonymous.Anonymous.Offset = WINDOWS_LOCK_OFFSET as u32;
        overlapped.Anonymous.Anonymous.OffsetHigh = (WINDOWS_LOCK_OFFSET >> 32) as u32;
        crate::win::check(LockFileEx(
            file.as_raw_handle(),
            flags,
            0,
            1,
            0,
            &mut overlapped,
        ))
    }
}

/// Take the lock, waiting for it.
pub fn exclusive(file: &File) -> io::Result<()> {
    #[cfg(unix)]
    {
        flock(file, libc::LOCK_EX)
    }
    #[cfg(windows)]
    {
        lock(file, 0x2) // exclusive
    }
}

/// `Ok(false)` if another holder has it.
pub fn try_exclusive(file: &File) -> io::Result<bool> {
    #[cfg(unix)]
    let taken = flock(file, libc::LOCK_EX | libc::LOCK_NB);
    #[cfg(windows)]
    let taken = lock(file, 0x2 | 0x1); // exclusive, fail immediately
    match taken {
        Ok(()) => Ok(true),
        Err(e) if e.kind() == io::ErrorKind::WouldBlock => Ok(false),
        #[cfg(windows)]
        Err(e) if e.raw_os_error() == Some(33) => Ok(false), // lock violation
        Err(e) => Err(e),
    }
}

/// A shared lock, without waiting. `Ok(false)` if a writer holds the file.
pub fn try_shared(file: &File) -> io::Result<bool> {
    #[cfg(unix)]
    let taken = flock(file, libc::LOCK_SH | libc::LOCK_NB);
    #[cfg(windows)]
    let taken = lock(file, 0x1); // fail immediately
    match taken {
        Ok(()) => Ok(true),
        Err(e) if e.kind() == io::ErrorKind::WouldBlock => Ok(false),
        #[cfg(windows)]
        Err(e) if e.raw_os_error() == Some(33) => Ok(false),
        Err(e) => Err(e),
    }
}

pub fn unlock(file: &File) -> io::Result<()> {
    #[cfg(unix)]
    {
        flock(file, libc::LOCK_UN)
    }
    #[cfg(windows)]
    {
        use std::os::windows::io::AsRawHandle;
        use windows_sys::Win32::Storage::FileSystem::UnlockFileEx;
        // SAFETY: as for locking.
        unsafe {
            let mut overlapped: windows_sys::Win32::System::IO::OVERLAPPED = std::mem::zeroed();
            overlapped.Anonymous.Anonymous.OffsetHigh = (WINDOWS_LOCK_OFFSET >> 32) as u32;
            crate::win::check(UnlockFileEx(file.as_raw_handle(), 0, 1, 0, &mut overlapped))
        }
    }
}
