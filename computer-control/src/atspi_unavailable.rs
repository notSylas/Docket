//! Stands where the Linux accessibility backend is on other systems. Computer control drives only a throwaway private
//! display, which these systems do not offer, so every way to configure it is refused. It never acts on a real desktop.
use crate::contract::{Action, Snapshot};
use crate::exec::{Backend, BackendError};

const UNAVAILABLE: &str = "computer control is not available on this operating system";

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LinuxConfig {
    pub display: String,
}

impl LinuxConfig {
    pub fn validate(
        _display: &str,
        _dbus: &str,
        _disposable: bool,
        _ambient_display: Option<&str>,
        _ambient_dbus: Option<&str>,
        _python: &str,
        _apps: &str,
    ) -> Result<Self, String> {
        Err(UNAVAILABLE.into())
    }

    pub fn from_env() -> Result<Self, String> {
        Err(UNAVAILABLE.into())
    }
}

#[derive(Debug, Clone, Default)]
pub struct Revocation;

impl Revocation {
    pub fn revoke(&self) {}
    pub fn grant(&self) {}
    pub fn revoked(&self) -> bool {
        true
    }
}

pub struct LinuxAtspi;

impl LinuxAtspi {
    pub fn new(_cfg: LinuxConfig, _revocation: Revocation) -> Self {
        LinuxAtspi
    }
}

impl Backend for LinuxAtspi {
    fn observe(&mut self) -> Result<Snapshot, BackendError> {
        Err(BackendError(UNAVAILABLE.into()))
    }
    fn perform(&mut self, _action: &Action) -> Result<(), BackendError> {
        Err(BackendError(UNAVAILABLE.into()))
    }
    fn sleep_ms(&mut self, _ms: u64) {}
    fn now_ms(&self) -> u64 {
        0
    }
}
