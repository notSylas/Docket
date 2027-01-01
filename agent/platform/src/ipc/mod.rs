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

/// The process serving at `path`, asked of the system on a live connection, so a reused number is never returned.
pub fn server_pid(path: &std::path::Path) -> Option<u32> {
    let stream = Stream::connect(path).ok()?;
    #[cfg(target_os = "linux")]
    {
        use std::os::fd::AsRawFd;
        let mut peer: libc::ucred = unsafe { std::mem::zeroed() };
        let mut size = std::mem::size_of::<libc::ucred>() as libc::socklen_t;
        // SAFETY: a connected socket and an out-value of the stated size.
        let done = unsafe {
            libc::getsockopt(
                stream.as_raw_fd(),
                libc::SOL_SOCKET,
                libc::SO_PEERCRED,
                (&mut peer as *mut libc::ucred).cast(),
                &mut size,
            )
        };
        (done == 0 && peer.pid > 0).then_some(peer.pid as u32)
    }
    #[cfg(target_os = "macos")]
    {
        use std::os::fd::AsRawFd;
        let mut pid: libc::pid_t = 0;
        let mut size = std::mem::size_of::<libc::pid_t>() as libc::socklen_t;
        // SAFETY: as above. Level 0 is SOL_LOCAL.
        let done = unsafe {
            libc::getsockopt(
                stream.as_raw_fd(),
                0,
                libc::LOCAL_PEERPID,
                (&mut pid as *mut libc::pid_t).cast(),
                &mut size,
            )
        };
        (done == 0 && pid > 0).then_some(pid as u32)
    }
    #[cfg(windows)]
    {
        stream.server_pid().ok()
    }
}
