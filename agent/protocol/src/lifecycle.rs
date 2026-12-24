//! Ownership of a daemon that a desktop app started.
//!
//! The rule: an app stops what it started, and only that. A daemon that was already running is never touched. A daemon the
//! app started runs in its own process group, so a signal aimed at the app (or its terminal) does not reach it by accident
//! and, when the app is told to stop, the whole group (daemon, any window or helper it started) can be stopped together. The
//! document worker runs in its own process group; the daemon stops it when it is told to stop (SIGTERM), which is the normal path.
//!
//! `DOCKET_SHARED_DAEMON=1` is the explicit exception: the app starts a daemon for the whole session and leaves it running
//! on exit, for other windows, the voice companion or a terminal to keep using.
use std::io;
use std::os::unix::process::CommandExt;
use std::path::Path;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicI32, Ordering};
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
    command
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .process_group(0);
    if !shared {
        // An owned daemon must not outlive the app that owns it, even when the app is killed (SIGKILL, a crash, the OOM killer):
        // none of the cleanup below can run then. The kernel sends the daemon SIGTERM when its parent thread ends, and the
        // daemon's own SIGTERM path stops the worker. The spawning thread is the app's main thread, which lives as long as the app.
        // SAFETY: prctl and getppid are async-signal-safe and touch no memory of the parent; this runs between fork and exec.
        unsafe {
            let parent = libc::getpid();
            command.pre_exec(move || {
                libc::prctl(
                    libc::PR_SET_PDEATHSIG,
                    libc::SIGTERM as libc::c_ulong,
                    0,
                    0,
                    0,
                );
                // The parent may already be gone between fork and the prctl call.
                if libc::getppid() != parent {
                    libc::raise(libc::SIGTERM);
                }
                Ok(())
            });
        }
    }
    let mut child = command.spawn()?;
    let pid = child.id();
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

fn group_alive(pgid: i32) -> bool {
    // SAFETY: signal 0 only checks that the group exists.
    unsafe { libc::kill(-pgid, 0) == 0 }
}

fn stop(child: &mut Child) {
    let pgid = child.id() as i32;
    // SAFETY: plain signals to a process group this process created.
    unsafe { libc::kill(pgid, libc::SIGTERM) };
    let start = Instant::now();
    let mut exited = false;
    while start.elapsed() < GRACE {
        if matches!(child.try_wait(), Ok(Some(_))) {
            exited = true;
            break;
        }
        std::thread::sleep(Duration::from_millis(25));
    }
    if !exited {
        // SAFETY: as above.
        unsafe { libc::kill(-pgid, libc::SIGKILL) };
        let _ = child.wait();
        return;
    }
    // The daemon is gone; whatever it started in the group (the worker, a window) is asked to stop, then forced.
    if group_alive(pgid) {
        // SAFETY: as above.
        unsafe { libc::kill(-pgid, libc::SIGTERM) };
        let start = Instant::now();
        while group_alive(pgid) && start.elapsed() < Duration::from_secs(2) {
            std::thread::sleep(Duration::from_millis(25));
        }
        if group_alive(pgid) {
            // SAFETY: as above.
            unsafe { libc::kill(-pgid, libc::SIGKILL) };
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

static SIGNAL_PIPE: AtomicI32 = AtomicI32::new(-1);

extern "C" fn on_signal(sig: libc::c_int) {
    let fd = SIGNAL_PIPE.load(Ordering::Relaxed);
    if fd >= 0 {
        let byte = sig as u8;
        // SAFETY: write(2) is async-signal-safe; the descriptor stays open for the life of the process.
        unsafe { libc::write(fd, (&byte as *const u8).cast(), 1) };
    }
}

/// On SIGTERM, SIGINT or SIGHUP stop the owned daemon (and its group), then end this process with status 128+signal.
/// The handler only writes one byte to a pipe; a thread does the work, so nothing unsafe runs in signal context.
pub fn install_signal_handlers() -> io::Result<()> {
    if SIGNAL_PIPE.load(Ordering::Relaxed) >= 0 {
        return Ok(());
    }
    let mut fds = [0i32; 2];
    // SAFETY: fds has room for two descriptors.
    if unsafe { libc::pipe2(fds.as_mut_ptr(), libc::O_CLOEXEC) } != 0 {
        return Err(io::Error::last_os_error());
    }
    SIGNAL_PIPE.store(fds[1], Ordering::Relaxed);
    let read_end = fds[0];
    for sig in [libc::SIGTERM, libc::SIGINT, libc::SIGHUP] {
        // SAFETY: a zeroed sigaction with our handler, restart flag and an empty mask.
        unsafe {
            let mut action: libc::sigaction = std::mem::zeroed();
            action.sa_sigaction = on_signal as extern "C" fn(libc::c_int) as usize;
            action.sa_flags = libc::SA_RESTART;
            libc::sigemptyset(&mut action.sa_mask);
            if libc::sigaction(sig, &action, std::ptr::null_mut()) != 0 {
                return Err(io::Error::last_os_error());
            }
        }
    }
    std::thread::Builder::new()
        .name("docket-signals".into())
        .spawn(move || {
            let mut byte = 0u8;
            loop {
                // SAFETY: reads one byte into a local.
                let n = unsafe { libc::read(read_end, (&mut byte as *mut u8).cast(), 1) };
                if n == 1 {
                    shutdown();
                    // SAFETY: ends the process without running destructors that might wait on a window system.
                    unsafe { libc::_exit(128 + i32::from(byte)) };
                }
                if n < 0 && io::Error::last_os_error().kind() != io::ErrorKind::Interrupted {
                    return;
                }
            }
        })?;
    Ok(())
}

#[cfg(test)]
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
