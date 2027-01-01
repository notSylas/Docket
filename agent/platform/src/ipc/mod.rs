//! Local connections between Docket's processes.
//!
//! Linux and macOS use Unix domain sockets. Windows uses named pipes: a socket path is mapped to a pipe name, the pipe
//! accepts only the current user (and the system), and remote clients are refused.

#[cfg(unix)]
pub use std::os::unix::net::{UnixListener as Listener, UnixStream as Stream};

#[cfg(windows)]
mod windows;
#[cfg(windows)]
pub use self::windows::{pipe_name, Listener, Stream};

#[cfg(feature = "tokio")]
mod asynch;
#[cfg(all(windows, feature = "tokio"))]
pub use asynch::AsyncListener;
#[cfg(feature = "tokio")]
pub use asynch::{child_channel, AsyncChannel, PendingChannel};

/// Whether a daemon answers at `path` right now.
pub fn answers(path: &std::path::Path) -> bool {
    Stream::connect(path).is_ok()
}

/// The descriptor number on Unix; the pipe name on Windows.
const APPROVAL: &str = if cfg!(windows) {
    "DOCKET_APPROVAL_PIPE"
} else {
    "DOCKET_APPROVAL_FD"
};

/// In a process started with [`child_channel`]: take the private channel to the parent. Call first, before any thread or
/// child process exists. `None` if there is none.
pub fn adopt_channel() -> Option<Stream> {
    let value = std::env::var_os(APPROVAL)?;
    std::env::remove_var(APPROVAL);
    #[cfg(unix)]
    {
        use std::os::fd::FromRawFd;
        let fd: i32 = value.to_str()?.parse().ok()?;
        // SAFETY: a flag on the named descriptor and ownership of it; the parent passed it for this purpose. F_SETFD fails
        // if it is not open. Close-on-exec keeps it out of this process's children.
        unsafe {
            if fd > 2 && libc::fcntl(fd, libc::F_SETFD, libc::FD_CLOEXEC) == 0 {
                return Some(Stream::from_raw_fd(fd));
            }
        }
        None
    }
    #[cfg(windows)]
    {
        Stream::connect_named(std::path::Path::new(&value)).ok()
    }
}
