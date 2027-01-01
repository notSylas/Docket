//! Starting, grouping and stopping child processes.
//!
//! A "group" is a Unix process group, or on Windows a job object. On Windows call [`adopt`] right after spawning a child
//! made with [`new_group`]; on Unix it does nothing. [`contain_descendants`] makes Windows end every descendant when this
//! process ends, however it ends.
use std::io;
use std::process::{Child, Command};

/// Start the child in a group of its own.
pub fn new_group(command: &mut Command) -> &mut Command {
    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        command.process_group(0)
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x0000_0200 | 0x0800_0000) // new process group, no console window
    }
}

/// Ask for the child to be told to stop when this process dies. Linux: the kernel sends SIGTERM. Windows: covered by
/// [`contain_descendants`]. macOS has no such facility: the child must notice its closed input pipe itself.
pub fn die_with_parent(command: &mut Command) -> &mut Command {
    #[cfg(target_os = "linux")]
    {
        use std::os::unix::process::CommandExt;
        // SAFETY: prctl, getpid and getppid are async-signal-safe and touch no memory of the parent.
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
                if libc::getppid() != parent {
                    libc::raise(libc::SIGTERM);
                }
                Ok(())
            });
        }
    }
    command
}

#[cfg(unix)]
mod imp {
    use super::{io, Child};

    pub fn adopt(_child: &Child) -> io::Result<()> {
        Ok(())
    }
    pub fn adopt_pid(_pid: u32) -> io::Result<()> {
        Ok(())
    }
    pub fn contain_descendants() -> io::Result<()> {
        Ok(())
    }
    fn signal(target: i32, sig: i32) -> bool {
        // SAFETY: sends a signal (or, with 0, only checks); no memory is involved.
        target != 0 && target != -1 && unsafe { libc::kill(target, sig) == 0 }
    }
    pub fn terminate_group(pid: u32) {
        signal(-(pid as i32), libc::SIGTERM);
    }
    pub fn kill_group(pid: u32) {
        signal(-(pid as i32), libc::SIGKILL);
    }
    pub fn group_alive(pid: u32) -> bool {
        signal(-(pid as i32), 0)
    }
    pub fn terminate(pid: u32) {
        signal(pid as i32, libc::SIGTERM);
    }
    pub fn kill(pid: u32) {
        signal(pid as i32, libc::SIGKILL);
    }
    pub fn alive(pid: u32) -> bool {
        signal(pid as i32, 0)
    }
}

#[cfg(windows)]
mod imp {
    use super::{io, Child};
    use crate::win::{check, Owned};
    use std::collections::HashMap;
    use std::ptr::null;
    use std::sync::{Mutex, MutexGuard, OnceLock};
    use windows_sys::Win32::Foundation::WAIT_TIMEOUT;
    use windows_sys::Win32::System::JobObjects::{
        AssignProcessToJobObject, CreateJobObjectW, JobObjectBasicAccountingInformation,
        JobObjectExtendedLimitInformation, QueryInformationJobObject, SetInformationJobObject,
        TerminateJobObject, JOBOBJECT_BASIC_ACCOUNTING_INFORMATION,
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    };
    use windows_sys::Win32::System::Threading::{
        GetCurrentProcess, OpenProcess, TerminateProcess, WaitForSingleObject, PROCESS_SET_QUOTA,
        PROCESS_SYNCHRONIZE, PROCESS_TERMINATE,
    };

    fn jobs() -> MutexGuard<'static, HashMap<u32, Owned>> {
        static JOBS: OnceLock<Mutex<HashMap<u32, Owned>>> = OnceLock::new();
        JOBS.get_or_init(Default::default)
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner)
    }

    fn kill_on_close_job() -> io::Result<Owned> {
        // SAFETY: an unnamed job with a locally built limit structure of the stated size.
        unsafe {
            let handle = CreateJobObjectW(null(), null());
            if handle.is_null() {
                return Err(io::Error::last_os_error());
            }
            let job = Owned(handle);
            let mut limits: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
            limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            check(SetInformationJobObject(
                job.0,
                JobObjectExtendedLimitInformation,
                std::ptr::from_ref(&limits).cast(),
                std::mem::size_of_val(&limits) as u32,
            ))?;
            Ok(job)
        }
    }

    fn open(pid: u32, access: u32) -> Option<Owned> {
        // SAFETY: opens a handle that `Owned` closes.
        let handle = unsafe { OpenProcess(access, 0, pid) };
        (!handle.is_null()).then(|| Owned(handle))
    }

    pub fn adopt_pid(pid: u32) -> io::Result<()> {
        let process = open(pid, PROCESS_SET_QUOTA | PROCESS_TERMINATE)
            .ok_or_else(io::Error::last_os_error)?;
        let job = kill_on_close_job()?;
        // SAFETY: two live handles.
        check(unsafe { AssignProcessToJobObject(job.0, process.0) })?;
        jobs().insert(pid, job);
        Ok(())
    }

    pub fn adopt(child: &Child) -> io::Result<()> {
        adopt_pid(child.id())
    }

    pub fn contain_descendants() -> io::Result<()> {
        static OUTER: OnceLock<Owned> = OnceLock::new();
        if OUTER.get().is_some() {
            return Ok(());
        }
        let job = kill_on_close_job()?;
        // SAFETY: a live job and the pseudo-handle of this process.
        check(unsafe { AssignProcessToJobObject(job.0, GetCurrentProcess()) })?;
        let _ = OUTER.set(job); // held until this process ends, which is what ends the descendants
        Ok(())
    }

    /// Windows has no request to stop a whole group; callers wait, then [`kill_group`].
    pub fn terminate_group(_pid: u32) {}

    pub fn kill_group(pid: u32) {
        if let Some(job) = jobs().remove(&pid) {
            // SAFETY: a live job handle.
            unsafe { TerminateJobObject(job.0, 1) };
        } else {
            kill(pid);
        }
    }

    pub fn group_alive(pid: u32) -> bool {
        let jobs = jobs();
        let Some(job) = jobs.get(&pid) else {
            return alive(pid);
        };
        // SAFETY: the buffer matches the information class.
        unsafe {
            let mut info: JOBOBJECT_BASIC_ACCOUNTING_INFORMATION = std::mem::zeroed();
            QueryInformationJobObject(
                job.0,
                JobObjectBasicAccountingInformation,
                std::ptr::from_mut(&mut info).cast(),
                std::mem::size_of_val(&info) as u32,
                std::ptr::null_mut(),
            ) != 0
                && info.ActiveProcesses > 0
        }
    }

    pub fn terminate(_pid: u32) {}

    pub fn kill(pid: u32) {
        if let Some(process) = open(pid, PROCESS_TERMINATE) {
            // SAFETY: a live process handle.
            unsafe { TerminateProcess(process.0, 1) };
        }
    }

    pub fn alive(pid: u32) -> bool {
        // SAFETY: a wait of zero on a live handle.
        open(pid, PROCESS_SYNCHRONIZE)
            .is_some_and(|p| unsafe { WaitForSingleObject(p.0, 0) } == WAIT_TIMEOUT)
    }
}

pub use imp::{
    adopt, adopt_pid, alive, contain_descendants, group_alive, kill, kill_group, terminate,
    terminate_group,
};

/// Call `stop` once when this process is asked to end (SIGTERM, SIGINT, SIGHUP; on Windows console close events), then
/// exit with status 128 plus the signal number.
pub fn on_termination(stop: fn()) -> io::Result<()> {
    termination::install(stop)
}

#[cfg(unix)]
mod termination {
    use super::io;
    use std::sync::atomic::{AtomicI32, Ordering};

    static PIPE: AtomicI32 = AtomicI32::new(-1);

    extern "C" fn on_signal(sig: libc::c_int) {
        let fd = PIPE.load(Ordering::Relaxed);
        if fd >= 0 {
            let byte = sig as u8;
            // SAFETY: write(2) is async-signal-safe; the descriptor stays open for the life of the process.
            unsafe { libc::write(fd, (&byte as *const u8).cast(), 1) };
        }
    }

    /// The handler only writes one byte to a pipe; a thread does the work, so nothing unsafe runs in signal context.
    pub fn install(stop: fn()) -> io::Result<()> {
        if PIPE.load(Ordering::Relaxed) >= 0 {
            return Ok(());
        }
        let mut fds = [0i32; 2];
        // SAFETY: fds has room for two descriptors. macOS has no pipe2, so close-on-exec is set afterwards there.
        unsafe {
            #[cfg(target_os = "linux")]
            let made = libc::pipe2(fds.as_mut_ptr(), libc::O_CLOEXEC);
            #[cfg(not(target_os = "linux"))]
            let made = libc::pipe(fds.as_mut_ptr());
            if made != 0 {
                return Err(io::Error::last_os_error());
            }
            #[cfg(not(target_os = "linux"))]
            for fd in fds {
                libc::fcntl(fd, libc::F_SETFD, libc::FD_CLOEXEC);
            }
        }
        PIPE.store(fds[1], Ordering::Relaxed);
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
                        stop();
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
}

#[cfg(windows)]
mod termination {
    use super::io;
    use std::sync::OnceLock;
    use windows_sys::Win32::System::Console::SetConsoleCtrlHandler;

    static STOP: OnceLock<fn()> = OnceLock::new();

    unsafe extern "system" fn on_event(_event: u32) -> i32 {
        if let Some(stop) = STOP.get() {
            stop();
        }
        std::process::exit(143)
    }

    pub fn install(stop: fn()) -> io::Result<()> {
        if STOP.set(stop).is_ok() {
            // SAFETY: registers a handler with the required signature.
            crate::win::check(unsafe { SetConsoleCtrlHandler(Some(on_event), 1) })?;
        }
        Ok(())
    }
}

/// [`new_group`] for the async runtime's commands, so it can sit in a builder chain.
#[cfg(feature = "tokio")]
pub trait NewGroup {
    fn new_group(&mut self) -> &mut Self;
}

#[cfg(feature = "tokio")]
impl NewGroup for tokio::process::Command {
    fn new_group(&mut self) -> &mut Self {
        new_group(self.as_std_mut());
        self
    }
}
