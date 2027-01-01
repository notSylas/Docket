//! Ctrl-C as a flag, for a program that wants to cancel its current work rather than end.
use std::sync::atomic::{AtomicBool, Ordering};

static INTERRUPTED: AtomicBool = AtomicBool::new(false);

#[cfg(unix)]
extern "C" fn on_interrupt(_: libc::c_int) {
    INTERRUPTED.store(true, Ordering::SeqCst);
}

#[cfg(windows)]
unsafe extern "system" fn on_interrupt(event: u32) -> i32 {
    if event != 0 {
        return 0; // only Ctrl-C
    }
    INTERRUPTED.store(true, Ordering::SeqCst);
    1
}

/// From now on Ctrl-C only sets the flag.
pub fn catch() {
    INTERRUPTED.store(false, Ordering::SeqCst);
    #[cfg(unix)]
    // SAFETY: the handler only stores to an atomic, which is async-signal-safe.
    unsafe {
        libc::signal(
            libc::SIGINT,
            on_interrupt as extern "C" fn(libc::c_int) as libc::sighandler_t,
        );
    }
    #[cfg(windows)]
    // SAFETY: registers a handler with the required signature.
    unsafe {
        windows_sys::Win32::System::Console::SetConsoleCtrlHandler(Some(on_interrupt), 1);
    }
}

/// Ctrl-C ends the program again.
pub fn release() {
    #[cfg(unix)]
    // SAFETY: restores the default action.
    unsafe {
        libc::signal(libc::SIGINT, libc::SIG_DFL);
    }
    #[cfg(windows)]
    // SAFETY: removes the handler added above.
    unsafe {
        windows_sys::Win32::System::Console::SetConsoleCtrlHandler(Some(on_interrupt), 0);
    }
}

/// Whether Ctrl-C was pressed since the last call.
pub fn take() -> bool {
    INTERRUPTED.swap(false, Ordering::SeqCst)
}
