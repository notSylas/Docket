//! Every operating system call Docket needs, in one place. Linux behaviour is the reference; where another system cannot
//! give the same guarantee the function returns [`unsupported`] or says so in its own documentation. Nothing here
//! replaces a missing protection with a weaker one silently.

pub mod fsx;
pub mod interrupt;
pub mod ipc;
pub mod lock;
pub mod places;
pub mod process;
pub mod sys;
pub mod time;
#[cfg(windows)]
mod win;

/// The error for a protection or feature this operating system does not provide here.
pub fn unsupported(what: &str) -> std::io::Error {
    std::io::Error::new(
        std::io::ErrorKind::Unsupported,
        format!("{what} is not available on this operating system"),
    )
}
