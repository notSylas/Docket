//! Where Docket keeps things on each system when nothing else is said. `DOCKET_*` variables override all of these.
//!
//! | | Linux | macOS | Windows |
//! |---|---|---|---|
//! | library | `~/.local/share/docket` | `~/Library/Application Support/Docket/library` | `%LOCALAPPDATA%\Docket\library` |
//! | settings | `~/.config/docket` | `~/Library/Application Support/Docket/config` | `%LOCALAPPDATA%\Docket\config` |
//!
//! Every function takes the environment as a lookup so a caller (and a test) decides which environment it means.

use std::ffi::OsString;
use std::path::PathBuf;

fn set(var: &dyn Fn(&str) -> Option<OsString>, name: &str) -> Option<PathBuf> {
    var(name).filter(|v| !v.is_empty()).map(PathBuf::from)
}

/// The person's home folder.
pub fn home(var: &dyn Fn(&str) -> Option<OsString>) -> Option<PathBuf> {
    let name = if cfg!(windows) { "USERPROFILE" } else { "HOME" };
    set(var, name)
}

#[cfg(windows)]
fn base(var: &dyn Fn(&str) -> Option<OsString>) -> Option<PathBuf> {
    set(var, "LOCALAPPDATA")
        .or_else(|| home(var).map(|h| h.join("AppData").join("Local")))
        .map(|d| d.join("Docket"))
}

#[cfg(target_os = "macos")]
fn base(var: &dyn Fn(&str) -> Option<OsString>) -> Option<PathBuf> {
    home(var).map(|h| h.join("Library/Application Support/Docket"))
}

/// The folder of Docket's settings files.
pub fn config_dir(var: &dyn Fn(&str) -> Option<OsString>) -> Option<PathBuf> {
    #[cfg(any(windows, target_os = "macos"))]
    {
        base(var).map(|d| d.join("config"))
    }
    #[cfg(not(any(windows, target_os = "macos")))]
    {
        set(var, "XDG_CONFIG_HOME")
            .or_else(|| home(var).map(|h| h.join(".config")))
            .map(|d| d.join("docket"))
    }
}

/// The library folder used when none was chosen.
pub fn library_dir(var: &dyn Fn(&str) -> Option<OsString>) -> Option<PathBuf> {
    #[cfg(any(windows, target_os = "macos"))]
    {
        base(var).map(|d| d.join("library"))
    }
    #[cfg(not(any(windows, target_os = "macos")))]
    {
        home(var).map(|h| h.join(".local/share/docket"))
    }
}
