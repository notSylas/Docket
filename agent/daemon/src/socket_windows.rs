//! The Windows form of the listening socket: a named pipe that only this user can open, refused to remote callers, never
//! served by two daemons at once. See `docket_platform::ipc`.

use docket_platform::ipc::AsyncListener;
use std::io;
use std::path::Path;
use tokio::net::windows::named_pipe::NamedPipeServer;

/// Bind the pipe that stands for `path`. The folder is still made private: other run files go there.
pub fn bind(path: &Path, _default_location: bool) -> io::Result<AsyncListener> {
    if let Some(parent) = path.parent().filter(|p| !p.as_os_str().is_empty()) {
        docket_platform::fsx::make_private_dir(parent)?;
    }
    AsyncListener::bind(path)
}

/// A listener that answers only the user it runs as: the system says who is at the other end of the pipe.
pub struct OwnerOnly {
    inner: AsyncListener,
}

impl OwnerOnly {
    pub fn new(inner: AsyncListener) -> Self {
        Self { inner }
    }
}

impl axum::serve::Listener for OwnerOnly {
    type Io = NamedPipeServer;
    type Addr = ();

    async fn accept(&mut self) -> (Self::Io, Self::Addr) {
        loop {
            match self.inner.accept().await {
                Ok(pipe) => return (pipe, ()),
                Err(error) => {
                    tracing::warn!(target: "docketd", %error, "a connection could not be accepted");
                    tokio::time::sleep(std::time::Duration::from_millis(100)).await;
                }
            }
        }
    }

    fn local_addr(&self) -> io::Result<Self::Addr> {
        Ok(())
    }
}
