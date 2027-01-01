//! Ownership of a daemon that a desktop app started.
//!
//! The rule: an app stops what it started, and only that. A daemon that was already running is never touched. A daemon the
//! app started runs in its own process group, so a signal aimed at the app (or its terminal) does not reach it by accident
//! and, when the app is told to stop, the whole group (daemon, any window or helper it started) can be stopped together. The
//! document worker runs in its own process group; the daemon stops it when it is told to stop (SIGTERM), which is the normal path.
//!
//! `DOCKET_SHARED_DAEMON=1` is the explicit exception: the app starts a daemon for the whole session and leaves it running
//! on exit, for other windows, the voice companion or a terminal to keep using.
use docket_platform::process;
use std::io;
use std::path::Path;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::{Duration, Instant};

/// How long the daemon gets to stop by itself after SIGTERM before the whole group is killed.
const GRACE: Duration = Duration::from_secs(5);

static OWNED: Mutex<Option<Child>> = Mutex::new(None);

/// `DOCKET_SHARED_DAEMON` is 1, true, yes or on.
pub fn shared_requested() -> bool {
    matches!(
        std::env::var("DOCKET_SHARED_DAEMON")
            .ok()
            .as_deref()
            .map(str::to_ascii_lowercase)
            .as_deref(),
        Some("1" | "true" | "yes" | "on")
    )
}

/// What became of a start request.
#[derive(Debug, PartialEq, Eq)]
pub enum Started {
    /// This process owns the daemon and will stop it (and its group) in [`shutdown`].
    Owned(u32),
    /// A shared session: the daemon was started and is left running when this process ends.
    Shared(u32),
}

/// Start `command` as the daemon. Its stdin is closed and its standard output discarded.
pub fn spawn_command(mut command: Command, shared: bool) -> io::Result<Started> {
    command.stdin(Stdio::null()).stdout(Stdio::null());
    process::new_group(&mut command);
    if !shared {
        // An owned daemon must not outlive the app that owns it, even when the app is killed: none of the cleanup below
        // can run then. Linux sends it SIGTERM (and the daemon's own path stops the worker); Windows ends it with the app.
        // macOS cannot, which is recorded as technical debt.
        process::die_with_parent(&mut command);
        process::contain_descendants()?;
    }
    let mut child = command.spawn()?;
    let pid = child.id();
    process::adopt(&child)?;
    if shared {
        // Reap it when it ends so a long session leaves no zombie; nothing else is done with it.
        std::thread::spawn(move || {
            let _ = child.wait();
        });
        return Ok(Started::Shared(pid));
    }
    let mut owned = OWNED
        .lock()
        .unwrap_or_else(std::sync::PoisonError::into_inner);
    if let Some(mut old) = owned.replace(child) {
        stop(&mut old);
    }
    Ok(Started::Owned(pid))
}

/// Start the daemon program at `bin` (shared or owned according to `DOCKET_SHARED_DAEMON`).
pub fn spawn_daemon(bin: &Path) -> io::Result<Started> {
    spawn_command(Command::new(bin), shared_requested())
}

fn stop(child: &mut Child) {
    let pid = child.id();
    process::terminate(pid);
    let start = Instant::now();
    let mut exited = false;
    // Windows has no request to stop, so there is nothing to wait for.
    while !cfg!(windows) && start.elapsed() < GRACE {
        if matches!(child.try_wait(), Ok(Some(_))) {
            exited = true;
            break;
        }
        std::thread::sleep(Duration::from_millis(25));
    }
    if !exited {
        process::kill_group(pid);
        let _ = child.wait();
        return;
    }
    // The daemon is gone; whatever it started in the group (the worker, a window) is asked to stop, then forced.
    if process::group_alive(pid) {
        process::terminate_group(pid);
        let start = Instant::now();
        while process::group_alive(pid) && start.elapsed() < Duration::from_secs(2) {
            std::thread::sleep(Duration::from_millis(25));
        }
        if process::group_alive(pid) {
            process::kill_group(pid);
        }
    }
}

/// Stop the daemon this process started, if it owns one. Safe to call twice and from any thread.
pub fn shutdown() {
    let taken = OWNED
        .lock()
        .unwrap_or_else(std::sync::PoisonError::into_inner)
        .take();
    if let Some(mut child) = taken {
        stop(&mut child);
    }
}

/// Whether this process currently owns a daemon.
pub fn owns_daemon() -> bool {
    OWNED
        .lock()
        .unwrap_or_else(std::sync::PoisonError::into_inner)
        .is_some()
}

/// When this process is asked to end, stop the owned daemon (and its group), then end with status 128+signal.
pub fn install_signal_handlers() -> io::Result<()> {
    process::on_termination(shutdown)
}

// The stand-in daemon is a shell script.
#[cfg(all(test, unix))]
mod tests {
    use super::*;

    fn alive(pid: i32) -> bool {
        // SAFETY: signal 0 checks existence only.
        unsafe { libc::kill(pid, 0) == 0 }
    }

    /// A daemon that starts a helper (like a worker) in its group.
    fn fake(dir: &Path, name: &str) -> (Command, std::path::PathBuf) {
        let pidfile = dir.join(format!("{name}.helper"));
        let mut c = Command::new("sh");
        c.arg("-c").arg(format!(
            "sleep 300 & echo $! > '{}'; wait",
            pidfile.display()
        ));
        (c, pidfile)
    }

    fn helper_pid(pidfile: &Path) -> i32 {
        for _ in 0..100 {
            if let Ok(t) = std::fs::read_to_string(pidfile) {
                if let Ok(p) = t.trim().parse() {
                    return p;
                }
            }
            std::thread::sleep(Duration::from_millis(20));
        }
        panic!("helper did not start");
    }

    #[test]
    fn owned_daemon_and_its_helpers_are_stopped_and_a_shared_one_is_left() {
        let dir = std::env::temp_dir().join(format!("docket-lifecycle-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();

        let (cmd, pidfile) = fake(&dir, "owned");
        let started = spawn_command(cmd, false).unwrap();
        assert!(matches!(started, Started::Owned(_)));
        assert!(owns_daemon());
        let helper = helper_pid(&pidfile);
        assert!(alive(helper));
        shutdown();
        assert!(!owns_daemon());
        let t = Instant::now();
        while alive(helper) && t.elapsed() < Duration::from_secs(3) {
            std::thread::sleep(Duration::from_millis(20));
        }
        assert!(
            !alive(helper),
            "the helper in the daemon's group must be stopped"
        );
        shutdown(); // twice is harmless

        let (cmd, pidfile) = fake(&dir, "shared");
        let Started::Shared(pid) = spawn_command(cmd, true).unwrap() else {
            panic!("expected shared")
        };
        assert!(
            !owns_daemon(),
            "a shared daemon is not registered for shutdown"
        );
        let helper = helper_pid(&pidfile);
        shutdown();
        assert!(
            alive(helper) && alive(pid as i32),
            "a shared daemon survives shutdown"
        );
        // SAFETY: cleanup of the processes this test started.
        unsafe { libc::kill(-(pid as i32), libc::SIGKILL) };
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn shared_request_is_explicit() {
        std::env::remove_var("DOCKET_SHARED_DAEMON");
        assert!(!shared_requested());
        std::env::set_var("DOCKET_SHARED_DAEMON", "1");
        assert!(shared_requested());
        std::env::set_var("DOCKET_SHARED_DAEMON", "no");
        assert!(!shared_requested());
        std::env::remove_var("DOCKET_SHARED_DAEMON");
    }
}
