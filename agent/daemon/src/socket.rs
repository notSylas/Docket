//! Creating the listening socket safely: private directory, no stale file,
//! mode 0600, and never a second daemon on the same path.

use std::fs;
use std::io;
use std::os::unix::fs::{DirBuilderExt, FileTypeExt, MetadataExt, PermissionsExt};
use std::os::unix::net::UnixStream;
use std::path::Path;
use tokio::net::UnixListener;

fn current_uid() -> io::Result<u32> {
    // SAFETY: geteuid has no preconditions and cannot fail.
    Ok(unsafe { libc::geteuid() })
}

/// Create `dir` with mode 0700 (and parents as needed). If it exists it must be
/// a real directory (not a symlink) owned by this user; its mode is tightened.
pub fn ensure_private_dir(dir: &Path) -> io::Result<()> {
    if let Some(parent) = dir.parent() {
        if !parent.as_os_str().is_empty() && !parent.exists() {
            fs::DirBuilder::new()
                .recursive(true)
                .mode(0o700)
                .create(parent)?;
        }
    }
    match fs::DirBuilder::new().mode(0o700).create(dir) {
        Ok(()) => {}
        Err(e) if e.kind() == io::ErrorKind::AlreadyExists => {}
        Err(e) => return Err(e),
    }
    let meta = fs::symlink_metadata(dir)?;
    if !meta.is_dir() {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            format!("{} is not a directory", dir.display()),
        ));
    }
    if meta.uid() != current_uid()? {
        return Err(io::Error::new(
            io::ErrorKind::PermissionDenied,
            format!("{} is owned by another user", dir.display()),
        ));
    }
    if meta.mode() & 0o777 != 0o700 {
        fs::set_permissions(dir, fs::Permissions::from_mode(0o700))?;
    }
    Ok(())
}

/// A socket's parent chosen by the user: theirs, and nobody else may put or remove names in it. A group that only they
/// are in (numbered as they are, the usual arrangement with umask 002) may write.
fn check_private_parent(dir: &Path) -> io::Result<()> {
    let meta = fs::metadata(dir)?;
    let uid = current_uid()?;
    let shared_group = meta.mode() & 0o020 != 0 && meta.gid() != uid;
    if meta.uid() != uid || meta.mode() & 0o002 != 0 || shared_group {
        return Err(io::Error::new(
            io::ErrorKind::PermissionDenied,
            format!(
                "{} is not a private directory of this user; put the socket in one (chmod 700)",
                dir.display()
            ),
        ));
    }
    Ok(())
}

/// Remove a leftover socket file, but refuse if a daemon still answers on it
/// or the path is not a socket.
pub fn clean_stale(path: &Path) -> io::Result<()> {
    let meta = match fs::symlink_metadata(path) {
        Ok(m) => m,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(()),
        Err(e) => return Err(e),
    };
    if !meta.file_type().is_socket() {
        return Err(io::Error::new(
            io::ErrorKind::AlreadyExists,
            format!("{} exists and is not a socket", path.display()),
        ));
    }
    match UnixStream::connect(path) {
        Ok(_) => Err(io::Error::new(
            io::ErrorKind::AddrInUse,
            "another docketd is already running",
        )),
        Err(_) => fs::remove_file(path),
    }
}

/// Bind the listener. `default_location` applies the strict private-directory
/// rule to the socket's parent; a parent chosen by the user is created private
/// if absent, and refused if others can write in it (its mode is not changed).
pub fn bind(path: &Path, default_location: bool) -> io::Result<UnixListener> {
    let parent = path
        .parent()
        .ok_or_else(|| io::Error::new(io::ErrorKind::InvalidInput, "socket path has no parent"))?;
    if default_location {
        ensure_private_dir(parent)?;
    } else {
        let parent = if parent.as_os_str().is_empty() {
            Path::new(".")
        } else {
            parent
        };
        if !parent.exists() {
            fs::DirBuilder::new()
                .recursive(true)
                .mode(0o700)
                .create(parent)?;
        }
        check_private_parent(parent)?;
    }
    clean_stale(path)?;
    let listener = UnixListener::bind(path)?;
    fs::set_permissions(path, fs::Permissions::from_mode(0o600))?;
    Ok(listener)
}

/// A listener that answers only the user it runs as, whatever the file modes have become: the kernel says who is at
/// the other end of a Unix socket.
pub struct OwnerOnly {
    inner: UnixListener,
    uid: u32,
}

impl OwnerOnly {
    pub fn new(inner: UnixListener) -> Self {
        // SAFETY: geteuid has no preconditions and cannot fail.
        let uid = unsafe { libc::geteuid() };
        Self { inner, uid }
    }
}

impl axum::serve::Listener for OwnerOnly {
    type Io = tokio::net::UnixStream;
    type Addr = tokio::net::unix::SocketAddr;

    async fn accept(&mut self) -> (Self::Io, Self::Addr) {
        loop {
            let (stream, address) = axum::serve::Listener::accept(&mut self.inner).await;
            match stream.peer_cred() {
                Ok(peer) if peer.uid() == self.uid => return (stream, address),
                _ => tracing::warn!(target: "docketd", "a connection from another user was closed"),
            }
        }
    }

    fn local_addr(&self) -> io::Result<Self::Addr> {
        self.inner.local_addr()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn only_the_owner_is_answered() {
        use axum::serve::Listener;
        use tokio::net::UnixStream;
        let tmp = tempfile::tempdir().unwrap();
        let sock = tmp.path().join("rt/docket/docketd.sock");
        let mut own = OwnerOnly::new(bind(&sock, true).unwrap());
        let _client = UnixStream::connect(&sock).await.unwrap();
        tokio::time::timeout(std::time::Duration::from_secs(2), own.accept())
            .await
            .expect("the owner is answered");
        // As if the service ran as someone else: the same caller is turned away.
        own.uid = own.uid.wrapping_add(1);
        let _client = UnixStream::connect(&sock).await.unwrap();
        let answered = tokio::time::timeout(std::time::Duration::from_millis(200), own.accept());
        assert!(answered.await.is_err());
    }

    #[tokio::test]
    async fn bind_sets_modes_and_replaces_stale_socket() {
        let tmp = tempfile::tempdir().unwrap();
        let dir = tmp.path().join("rt").join("docket");
        let sock = dir.join("docketd.sock");
        // loosen to prove tightening
        fs::create_dir_all(&dir).unwrap();
        fs::set_permissions(&dir, fs::Permissions::from_mode(0o755)).unwrap();
        let l = bind(&sock, true).unwrap();
        assert_eq!(fs::metadata(&dir).unwrap().mode() & 0o777, 0o700);
        assert_eq!(fs::metadata(&sock).unwrap().mode() & 0o777, 0o600);
        // a live daemon blocks a second bind
        assert_eq!(
            bind(&sock, true).unwrap_err().kind(),
            io::ErrorKind::AddrInUse
        );
        // stale file (listener gone) is cleaned
        drop(l);
        // Other tests start programs; between fork and exec such a child still holds the listener, so give it a moment.
        let l2 = (0..100)
            .find_map(|_| {
                let l = bind(&sock, true).ok();
                if l.is_none() {
                    std::thread::sleep(std::time::Duration::from_millis(10));
                }
                l
            })
            .expect("a socket whose listener is gone is replaced");
        drop(l2);
    }

    #[tokio::test]
    async fn a_chosen_directory_others_can_write_in_is_refused() {
        let tmp = tempfile::tempdir().unwrap();
        let dir = tmp.path().join("shared");
        fs::create_dir(&dir).unwrap();
        for mode in [0o777, 0o707, 0o1777] {
            fs::set_permissions(&dir, fs::Permissions::from_mode(mode)).unwrap();
            assert!(bind(&dir.join("d.sock"), false).is_err(), "{mode:o}");
        }
        fs::set_permissions(&dir, fs::Permissions::from_mode(0o755)).unwrap();
        bind(&dir.join("d.sock"), false).unwrap();
        assert_eq!(fs::metadata(&dir).unwrap().mode() & 0o777, 0o755);
        // A shared group that may write is as open as everyone; only checkable where the user is in one.
        let other = std::process::Command::new("id")
            .arg("-G")
            .output()
            .ok()
            .and_then(|o| String::from_utf8(o.stdout).ok())
            .unwrap_or_default()
            .split_whitespace()
            .filter_map(|g| g.parse::<u32>().ok())
            .find(|g| *g != current_uid().unwrap());
        if let Some(gid) = other {
            std::os::unix::fs::chown(&dir, None, Some(gid)).unwrap();
            fs::set_permissions(&dir, fs::Permissions::from_mode(0o770)).unwrap();
            assert!(bind(&dir.join("e.sock"), false).is_err());
        }
    }

    #[test]
    fn refuses_non_socket_and_symlinked_dir() {
        let tmp = tempfile::tempdir().unwrap();
        let file = tmp.path().join("x.sock");
        fs::write(&file, b"hi").unwrap();
        assert!(clean_stale(&file).is_err());
        assert!(file.exists(), "must not delete a regular file");
        let real = tmp.path().join("real");
        fs::create_dir(&real).unwrap();
        let link = tmp.path().join("link");
        std::os::unix::fs::symlink(&real, &link).unwrap();
        assert!(ensure_private_dir(&link).is_err());
    }
}
