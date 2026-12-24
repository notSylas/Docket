//! The few settings the app itself keeps, in one small JSON file in the user's config folder.
//!
//! Today that is the model endpoint: the address of the Ollama-compatible server the service talks to. It is applied when
//! this app starts its own service (as `DOCKET_KERNEL_MODEL_ADDR`, `DOCKET_KERNEL_EMBED_ADDR` and `OLLAMA_HOST`); a service
//! that was already running keeps the address it started with, and the settings screen says so. The same rule the service
//! enforces is checked here first: a model endpoint must be on this computer (loopback), because documents and questions
//! are sent to it. Nothing is ever read from or written to the document library.
use serde::{Deserialize, Serialize};
use std::net::{SocketAddr, ToSocketAddrs};
use std::path::{Path, PathBuf};

pub const DEFAULT_ENDPOINT: &str = "127.0.0.1:11434";

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct Settings {
    /// As typed by the user, kept so the field shows what they wrote; `None` means the default.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub model_endpoint: Option<String>,
}

/// `DOCKET_APP_SETTINGS` (a file), else `$XDG_CONFIG_HOME/docket/app-settings.json`, else `~/.config/docket/app-settings.json`.
pub fn path() -> Option<PathBuf> {
    if let Some(p) = std::env::var_os("DOCKET_APP_SETTINGS").filter(|p| !p.is_empty()) {
        return Some(PathBuf::from(p));
    }
    let base = std::env::var_os("XDG_CONFIG_HOME")
        .filter(|p| !p.is_empty())
        .map(PathBuf::from)
        .or_else(|| {
            std::env::var_os("HOME")
                .filter(|p| !p.is_empty())
                .map(|h| PathBuf::from(h).join(".config"))
        })?;
    Some(base.join("docket").join("app-settings.json"))
}

pub fn load(file: &Path) -> Settings {
    std::fs::read_to_string(file)
        .ok()
        .and_then(|t| serde_json::from_str(&t).ok())
        .unwrap_or_default()
}

pub fn save(file: &Path, s: &Settings) -> Result<(), String> {
    if let Some(dir) = file.parent() {
        std::fs::create_dir_all(dir)
            .map_err(|e| format!("could not create the settings folder: {e}"))?;
    }
    let text = serde_json::to_string_pretty(s).map_err(|e| e.to_string())?;
    let tmp = file.with_extension("json.tmp");
    std::fs::write(&tmp, text)
        .and_then(|()| std::fs::rename(&tmp, file))
        .map_err(|e| format!("could not save the settings: {e}"))
}

/// `host:port` or `http://host:port`, on this computer only. `localhost` is accepted and resolved to the loopback address.
pub fn parse_endpoint(text: &str) -> Result<SocketAddr, String> {
    let t = text.trim();
    let t = t.strip_prefix("http://").unwrap_or(t).trim_end_matches('/');
    if t.is_empty() {
        return Err("Enter an address such as 127.0.0.1:11434.".into());
    }
    if t.contains("://") || t.contains('/') {
        return Err("Use the form host:port, for example 127.0.0.1:11434.".into());
    }
    let addrs: Vec<SocketAddr> = t
        .to_socket_addrs()
        .map_err(|_| "Use the form host:port, for example 127.0.0.1:11434.".to_string())?
        .collect();
    pick_loopback(&addrs)
}

/// The IPv4 loopback address among those a name resolved to, in whatever order they came: `localhost` is `::1` first on
/// some systems. The service takes the same rule, so both sides stay with one address family.
fn pick_loopback(addrs: &[SocketAddr]) -> Result<SocketAddr, String> {
    if let Some(addr) = addrs.iter().find(|a| a.is_ipv4() && a.ip().is_loopback()) {
        return Ok(*addr);
    }
    if addrs.iter().any(|a| a.ip().is_loopback()) {
        return Err("Use an IPv4 loopback address such as 127.0.0.1:11434.".into());
    }
    Err("The model endpoint must be on this computer (127.0.0.1 or localhost): your documents are sent to it.".into())
}

/// What the service is started with.
pub fn apply(s: &Settings, command: &mut std::process::Command) {
    let Some(text) = s.model_endpoint.as_deref() else {
        return;
    };
    if let Ok(addr) = parse_endpoint(text) {
        command
            .env("DOCKET_KERNEL_MODEL_ADDR", addr.to_string())
            .env("DOCKET_KERNEL_EMBED_ADDR", addr.to_string())
            .env("OLLAMA_HOST", addr.to_string());
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_loopback_endpoints_are_accepted() {
        assert_eq!(
            parse_endpoint("127.0.0.1:11434").unwrap().to_string(),
            "127.0.0.1:11434"
        );
        assert_eq!(
            parse_endpoint(" http://127.0.0.1:9000/ ").unwrap().port(),
            9000
        );
        assert_eq!(parse_endpoint("localhost:11500").unwrap().port(), 11500);
        for bad in [
            "",
            "10.0.0.5:11434",
            "example.com:80",
            "http://192.168.1.2:11434",
            "127.0.0.1",
            "https://127.0.0.1:1/x",
            "[::1]:11434",
        ] {
            assert!(parse_endpoint(bad).is_err(), "{bad} must be refused");
        }
    }

    #[test]
    fn a_name_with_both_loopbacks_gives_the_ipv4_one_in_either_order() {
        let v4: SocketAddr = "127.0.0.1:1".parse().unwrap();
        let v6: SocketAddr = "[::1]:1".parse().unwrap();
        let outside: SocketAddr = "10.0.0.5:1".parse().unwrap();
        assert_eq!(pick_loopback(&[v6, v4]).unwrap(), v4);
        assert_eq!(pick_loopback(&[v4, v6]).unwrap(), v4);
        assert!(pick_loopback(&[v6]).is_err());
        assert!(pick_loopback(&[outside]).is_err());
    }

    #[test]
    fn settings_round_trip_in_a_scratch_folder_and_garbage_means_defaults() {
        let dir = std::env::temp_dir().join(format!("docket-settings-{}", std::process::id()));
        let file = dir.join("nested/app-settings.json");
        assert_eq!(load(&file), Settings::default());
        let s = Settings {
            model_endpoint: Some("127.0.0.1:11500".into()),
        };
        save(&file, &s).unwrap();
        assert_eq!(load(&file), s);
        std::fs::write(&file, "not json").unwrap();
        assert_eq!(load(&file), Settings::default());
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn the_endpoint_reaches_the_service_environment() {
        let mut c = std::process::Command::new("true");
        apply(
            &Settings {
                model_endpoint: Some("localhost:11500".into()),
            },
            &mut c,
        );
        let env: Vec<_> = c
            .get_envs()
            .filter_map(|(k, v)| Some((k.to_str()?.to_string(), v?.to_str()?.to_string())))
            .collect();
        assert!(env.contains(&("DOCKET_KERNEL_MODEL_ADDR".into(), "127.0.0.1:11500".into())));
        let mut none = std::process::Command::new("true");
        apply(
            &Settings {
                model_endpoint: Some("8.8.8.8:1".into()),
            },
            &mut none,
        );
        assert_eq!(
            none.get_envs().count(),
            0,
            "a refused endpoint is never passed on"
        );
    }
}
