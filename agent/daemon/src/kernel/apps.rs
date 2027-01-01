//! Native applications: a short list this code owns. Nothing is read from `.desktop` files and no command line comes
//! from a request or a model. Each runs in `bwrap` with no network, an empty home and only the one file it was given —
//! the approved bytes themselves, so that what it opens cannot be swapped underneath it. Docket closes only what it
//! started, and everything it started ends with it.
// Most of this module is the Linux implementation.
#![cfg_attr(not(target_os = "linux"), allow(dead_code, unused_imports))]

use serde_json::{json, Value};
#[cfg(target_os = "linux")]
use std::io::{Seek, Write};
#[cfg(target_os = "linux")]
use std::os::fd::{AsRawFd, FromRawFd};
use std::path::PathBuf;
use std::process::Stdio;
use std::sync::{Mutex, MutexGuard, PoisonError};
use std::time::Duration;
use tokio::io::{AsyncBufReadExt, BufReader};

#[derive(Debug)]
pub struct App {
    pub id: &'static str,
    pub name: &'static str,
    script: &'static str,
    pub types: &'static [&'static str],
}

pub const APPS: [App; 2] = [
    App {
        id: "viewer",
        name: "Text viewer",
        script: "viewer.py",
        types: &["md", "txt", "csv"],
    },
    App {
        id: "table",
        name: "Table viewer",
        script: "table.py",
        types: &["csv"],
    },
];

const MAX_OPEN: usize = 4;
/// Where the descriptor with the file's bytes is found by `bwrap`.
#[cfg(target_os = "linux")]
const DATA_FD: i32 = 200;

fn extension(name: &str) -> String {
    name.rsplit_once('.')
        .map_or_else(String::new, |(_, e)| e.to_lowercase())
}

/// The registered application a person means. Only a registered one can be the answer.
pub fn find(said: &str) -> Option<&'static App> {
    let s = said.to_lowercase();
    let s = s
        .trim()
        .trim_start_matches("the ")
        .trim_end_matches(" app")
        .trim();
    APPS.iter()
        .find(|a| s == a.id || s == a.name.to_lowercase())
}

/// The application for a file when none was named.
pub fn default_for(name: &str) -> Option<&'static App> {
    let e = extension(name);
    APPS.iter().find(|a| a.types.contains(&e.as_str()))
}

pub fn opens(app: &App, name: &str) -> bool {
    app.types.contains(&extension(name).as_str())
}

struct Running {
    id: String,
    app: &'static str,
    path: String,
    child: tokio::process::Child,
    report: Value,
}

pub struct Apps {
    dir: PathBuf,
    running: Mutex<Vec<Running>>,
}

#[cfg(target_os = "linux")]
/// An anonymous file holding the bytes, read position at the start.
fn memory_file(bytes: &[u8]) -> std::io::Result<std::fs::File> {
    // SAFETY: a static NUL-terminated name; the descriptor is owned by the File returned.
    let fd = unsafe { libc::memfd_create(c"docket-app-file".as_ptr(), libc::MFD_CLOEXEC) };
    if fd < 0 {
        return Err(std::io::Error::last_os_error());
    }
    // SAFETY: a fresh descriptor.
    let mut f = unsafe { std::fs::File::from_raw_fd(fd) };
    f.write_all(bytes)?;
    f.rewind()?;
    Ok(f)
}

impl Apps {
    pub fn new(dir: PathBuf) -> Apps {
        Apps {
            dir,
            running: Mutex::new(vec![]),
        }
    }

    fn running(&self) -> MutexGuard<'_, Vec<Running>> {
        self.running.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// The test applications run only inside the Linux sandbox.
    #[cfg(not(target_os = "linux"))]
    pub async fn open(
        &self,
        _id: &str,
        _app: &'static App,
        _path: &str,
        _bytes: &[u8],
    ) -> Result<Value, String> {
        Err("applications are not available on this operating system".into())
    }

    #[cfg(target_os = "linux")]
    /// Start the application on these bytes and wait for it to say what it opened.
    pub async fn open(
        &self,
        id: &str,
        app: &'static App,
        path: &str,
        bytes: &[u8],
    ) -> Result<Value, String> {
        {
            let mut r = self.running();
            r.retain_mut(|x| matches!(x.child.try_wait(), Ok(None)));
            if r.len() >= MAX_OPEN {
                return Err("too many applications are already open; close one first".into());
            }
        }
        let script = self.dir.join(app.script);
        if !script.is_file() {
            return Err("that application is not installed".into());
        }
        let name = path.rsplit('/').next().unwrap_or(path);
        let data =
            memory_file(bytes).map_err(|_| "the file could not be handed over".to_string())?;
        let fd = data.as_raw_fd();
        let mut command = tokio::process::Command::new("/usr/bin/bwrap");
        command
            .env_clear()
            .args([
                "--unshare-all",
                "--die-with-parent",
                "--new-session",
                "--clearenv",
                "--ro-bind",
                "/usr",
                "/usr",
                "--symlink",
                "usr/lib",
                "/lib",
                "--symlink",
                "usr/lib64",
                "/lib64",
                "--symlink",
                "usr/bin",
                "/bin",
                "--proc",
                "/proc",
                "--dev",
                "/dev",
                "--tmpfs",
                "/tmp",
                "--tmpfs",
                "/home",
                "--ro-bind",
            ])
            .arg(&script)
            .arg("/app/main.py")
            .arg("--ro-bind-data")
            .arg(DATA_FD.to_string())
            .arg(format!("/doc/{name}"))
            .args(["--chdir", "/", "/usr/bin/python3", "-I", "/app/main.py"])
            .arg(format!("/doc/{name}"))
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .kill_on_drop(true);
        // SAFETY: only async-signal-safe calls between fork and exec; dup2 clears close-on-exec on the copy.
        unsafe {
            command.pre_exec(move || {
                if fd == DATA_FD {
                    libc::fcntl(fd, libc::F_SETFD, 0);
                } else if libc::dup2(fd, DATA_FD) < 0 {
                    return Err(std::io::Error::last_os_error());
                }
                Ok(())
            });
        }
        let mut child = command
            .spawn()
            .map_err(|_| "the sandbox could not be started".to_string())?;
        let out = child
            .stdout
            .take()
            .ok_or("the application gave no output")?;
        let mut line = String::new();
        let read = tokio::time::timeout(
            Duration::from_secs(8),
            BufReader::new(out).read_line(&mut line),
        )
        .await;
        let report: Value = match read {
            Ok(Ok(n)) if n > 0 && n < 4096 => serde_json::from_str(&line)
                .map_err(|_| "the application's report could not be read".to_string())?,
            _ => return Err("the application did not report that it opened the file".into()),
        };
        self.running().push(Running {
            id: id.into(),
            app: app.id,
            path: path.into(),
            child,
            report: report.clone(),
        });
        Ok(report)
    }

    /// What Docket started, as it stands now.
    pub fn status(&self) -> Vec<Value> {
        self.running().iter_mut().map(|x| {
            let state = match x.child.try_wait() {
                Ok(None) => "running",
                _ => "exited",
            };
            json!({"id": x.id, "app": x.app, "path": x.path, "state": state, "pid": x.child.id(), "report": x.report})
        }).collect()
    }

    /// Stop the ones chosen, among those Docket started. Returns (application, file) of each that was running.
    pub async fn close(&self, chosen: impl Fn(&str, &str, &str) -> bool) -> Vec<(String, String)> {
        let taken: Vec<Running> = {
            let mut r = self.running();
            let (out, keep) = std::mem::take(&mut *r)
                .into_iter()
                .partition(|x| chosen(&x.id, x.app, &x.path));
            *r = keep;
            out
        };
        let mut closed = vec![];
        for mut x in taken {
            let was_running = matches!(x.child.try_wait(), Ok(None));
            let _ = x.child.start_kill();
            let _ = tokio::time::timeout(Duration::from_secs(3), x.child.wait()).await;
            if was_running {
                closed.push((x.app.to_string(), x.path));
            }
        }
        closed
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_registered_applications_can_be_named() {
        assert_eq!(find("the viewer").map(|a| a.id), Some("viewer"));
        assert_eq!(find("Table Viewer").map(|a| a.id), Some("table"));
        for bad in [
            "gedit",
            "viewer; rm -rf /",
            "/usr/bin/python3",
            "bash",
            "xdg-open",
            "",
        ] {
            assert!(find(bad).is_none(), "{bad}");
        }
        assert_eq!(default_for("a/b.CSV").map(|a| a.id), Some("viewer"));
        assert!(
            default_for("run.sh").is_none() && !opens(&APPS[1], "a.md") && opens(&APPS[1], "a.csv")
        );
    }
}
