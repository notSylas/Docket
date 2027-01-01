//! The daemon's side: async accept, and a private channel to a child it starts.
use std::io;
use std::process::Command;
use tokio::io::{AsyncRead, AsyncWrite};

/// One end of a private channel.
pub trait AsyncChannel: AsyncRead + AsyncWrite + Send + Unpin {}
impl<T: AsyncRead + AsyncWrite + Send + Unpin> AsyncChannel for T {}

#[cfg(unix)]
mod imp {
    use super::{io, Command};
    use std::os::fd::AsRawFd;
    use std::os::unix::net::UnixStream;
    use std::os::unix::process::CommandExt;

    const CHANNEL_FD: i32 = 3;

    pub struct Pending {
        ours: UnixStream,
        _theirs: UnixStream,
    }

    pub fn prepare(command: &mut Command) -> io::Result<Pending> {
        let (ours, theirs) = UnixStream::pair()?;
        command.env(super::super::APPROVAL, CHANNEL_FD.to_string());
        let fd = theirs.as_raw_fd();
        // SAFETY: only async-signal-safe calls between fork and exec; dup2 clears close-on-exec on the copy.
        unsafe {
            command.pre_exec(move || {
                if fd == CHANNEL_FD {
                    libc::fcntl(fd, libc::F_SETFD, 0);
                } else if libc::dup2(fd, CHANNEL_FD) < 0 {
                    return Err(io::Error::last_os_error());
                }
                Ok(())
            });
        }
        Ok(Pending {
            ours,
            _theirs: theirs,
        })
    }

    pub async fn connect(
        pending: Pending,
        _child: u32,
    ) -> io::Result<Box<dyn super::AsyncChannel>> {
        pending.ours.set_nonblocking(true)?;
        Ok(Box::new(tokio::net::UnixStream::from_std(pending.ours)?))
    }
}

#[cfg(windows)]
mod imp {
    use super::{io, Command};
    use crate::win::OwnerOnlySecurity;
    use std::os::windows::io::AsRawHandle;
    use std::time::Duration;
    use tokio::net::windows::named_pipe::{NamedPipeServer, ServerOptions};
    use windows_sys::Win32::System::Pipes::GetNamedPipeClientProcessId;

    pub(super) fn server(name: &str, first: bool, instances: usize) -> io::Result<NamedPipeServer> {
        let security = OwnerOnlySecurity::new(false)?;
        let mut attributes = security.attributes();
        let mut options = ServerOptions::new();
        options
            .first_pipe_instance(first)
            .reject_remote_clients(true)
            .max_instances(instances);
        // SAFETY: the attributes and the descriptor they point to live until the call returns.
        unsafe {
            options.create_with_security_attributes_raw(
                name,
                std::ptr::from_mut(&mut attributes).cast(),
            )
        }
    }

    pub(super) fn client_pid(pipe: &NamedPipeServer) -> io::Result<u32> {
        let mut pid = 0;
        // SAFETY: a connected pipe handle and a local out-value.
        crate::win::check(unsafe { GetNamedPipeClientProcessId(pipe.as_raw_handle(), &mut pid) })?;
        Ok(pid)
    }

    pub struct Pending {
        pipe: NamedPipeServer,
    }

    /// A pipe with an unguessable name that takes a single connection. [`connect`] then accepts it only from the very
    /// process that was started, which the system identifies.
    pub fn prepare(command: &mut Command) -> io::Result<Pending> {
        let mut random = [0u8; 16];
        crate::sys::random(&mut random)?;
        let name = format!(
            r"\\.\pipe\docket-approval-{}",
            random
                .iter()
                .map(|b| format!("{b:02x}"))
                .collect::<String>()
        );
        let pipe = server(&name, true, 1)?;
        command.env(super::super::APPROVAL, &name);
        Ok(Pending { pipe })
    }

    pub async fn connect(pending: Pending, child: u32) -> io::Result<Box<dyn super::AsyncChannel>> {
        tokio::time::timeout(Duration::from_secs(60), pending.pipe.connect())
            .await
            .map_err(|_| {
                io::Error::new(
                    io::ErrorKind::TimedOut,
                    "the approval window did not connect",
                )
            })??;
        if client_pid(&pending.pipe)? != child {
            return Err(io::Error::new(
                io::ErrorKind::PermissionDenied,
                "another process took the approval channel",
            ));
        }
        Ok(Box::new(pending.pipe))
    }
}

pub use imp::Pending as PendingChannel;

/// Arrange for `command`'s child to get a channel no other process can use. After starting it, call
/// [`PendingChannel::connect`] with its process id.
pub fn child_channel(command: &mut Command) -> io::Result<PendingChannel> {
    imp::prepare(command)
}

impl PendingChannel {
    pub async fn connect(self, child: u32) -> io::Result<Box<dyn AsyncChannel>> {
        imp::connect(self, child).await
    }
}

/// The Windows listener: one pipe instance waiting at all times, callers of other users turned away.
#[cfg(windows)]
pub struct AsyncListener {
    name: String,
    waiting: tokio::net::windows::named_pipe::NamedPipeServer,
}

#[cfg(windows)]
impl AsyncListener {
    /// Fails if anything already serves this name, so there is never a second daemon on it.
    pub fn bind(path: &std::path::Path) -> io::Result<Self> {
        let name = super::pipe_name(path);
        let waiting = imp::server(&name, true, 254).map_err(|e| {
            if e.kind() == io::ErrorKind::PermissionDenied {
                io::Error::new(
                    io::ErrorKind::AddrInUse,
                    "another docketd is already running",
                )
            } else {
                e
            }
        })?;
        Ok(Self { name, waiting })
    }

    pub async fn accept(&mut self) -> io::Result<tokio::net::windows::named_pipe::NamedPipeServer> {
        loop {
            self.waiting.connect().await?;
            let next = imp::server(&self.name, false, 254)?;
            let connected = std::mem::replace(&mut self.waiting, next);
            if imp::client_pid(&connected)
                .and_then(crate::win::same_user)
                .unwrap_or(false)
            {
                return Ok(connected);
            }
        }
    }
}
