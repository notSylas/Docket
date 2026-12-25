//! The model endpoint setting. It is kept in `<config>/docket/provider.env`, the file `docket-provider` writes and the
//! packaged launchers read, so it applies when the service next starts. The rule is the daemon's: this computer, or an
//! https server elsewhere once the file already allows one. No `ALLOW_` key is ever written or removed here: letting
//! document text leave this computer stays a `docket-provider` decision.
use serde_json::{json, Value};
use std::ffi::OsString;
use std::io::Write;
use std::net::Ipv4Addr;
use std::path::{Path, PathBuf};

/// What the daemon and the launchers use when nothing says otherwise.
const DEFAULT: &str = "127.0.0.1:11434";
const KEY: &str = "OLLAMA_HOST";
/// Other names that would win over `OLLAMA_HOST`; a choice made here replaces them.
const SHADOWING: [&str; 2] = ["DOCKET_INFERENCE_HOST", "DOCKET_KERNEL_MODEL_ADDR"];
const ALLOW_REMOTE: &str = "DOCKET_ALLOW_REMOTE_INFERENCE";
pub const NO_FILE: &str = "There is no configuration folder to keep the setting in.";

type Var<'a> = &'a dyn Fn(&str) -> Option<OsString>;

fn set(var: Var, name: &str) -> Option<PathBuf> {
    var(name).filter(|v| !v.is_empty()).map(PathBuf::from)
}

fn config_dir() -> Option<PathBuf> {
    let var: Var = &|n| std::env::var_os(n);
    Some(set(var, "XDG_CONFIG_HOME").or_else(|| set(var, "HOME").map(|h| h.join(".config")))?.join("docket"))
}

/// `DOCKET_CONFIG_FILE` names another file. An isolated run has no file unless one is named.
fn file_from(var: Var) -> Option<PathBuf> {
    if let Some(named) = set(var, "DOCKET_CONFIG_FILE") {
        return Some(named);
    }
    if var("DOCKET_ISOLATED").is_some_and(|v| v == "1") {
        return None;
    }
    Some(set(var, "XDG_CONFIG_HOME").or_else(|| set(var, "HOME").map(|h| h.join(".config")))?.join("docket/provider.env"))
}

pub fn file() -> Option<PathBuf> {
    file_from(&|n| std::env::var_os(n))
}

/// The address as it is saved: `http://ip:port` for this computer (given as `host:port` or `http://host:port`, where the
/// host is `localhost` or an IPv4 loopback address), or `https://host[:port]` for another one, only if `allow_remote`.
/// No name is looked up.
pub fn parse(text: &str, allow_remote: bool) -> Result<String, String> {
    const FORM: &str = "Use the form host:port, for example 127.0.0.1:11434.";
    const LOCAL: &str = "The model endpoint must be on this computer (127.0.0.1 or localhost): your documents are sent to it.";
    let t = text.trim();
    if let Some(rest) = t.strip_prefix("https://") {
        let authority = rest.trim_end_matches('/');
        let (host, port) = match authority.rsplit_once(':') {
            Some((host, port)) => (host, Some(port.parse::<u16>().ok().filter(|p| *p != 0).ok_or(FORM)?)),
            None => (authority, None),
        };
        if host.is_empty() || host.len() > 253 || !host.chars().all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '-')) {
            return Err(FORM.into());
        }
        let numeric = host.chars().all(|c| c.is_ascii_digit() || c == '.');
        let ip = host.parse::<Ipv4Addr>().ok();
        if numeric && ip.is_none() {
            return Err(FORM.into());
        }
        if is_local_host(host) || ip.is_some_and(|ip| ip.is_unspecified()) {
            return Err("For a model on this computer use the form host:port, for example 127.0.0.1:11434.".into());
        }
        if !allow_remote {
            return Err(format!("{LOCAL} A server elsewhere must first be allowed with: docket-provider allow-remote on."));
        }
        return Ok(format!("https://{host}{}", port.map(|p| format!(":{p}")).unwrap_or_default()));
    }
    let t = t.strip_prefix("http://").unwrap_or(t).trim_end_matches('/');
    if t.is_empty() {
        return Err("Enter an address such as 127.0.0.1:11434.".into());
    }
    if t.contains('/') || t.contains('@') {
        return Err(FORM.into());
    }
    let (host, port) = t.rsplit_once(':').ok_or(FORM)?;
    let port: u16 = port.parse().ok().filter(|p| *p != 0).ok_or(FORM)?;
    let ip: Ipv4Addr = if host.eq_ignore_ascii_case("localhost") { Ipv4Addr::LOCALHOST } else { host.parse().map_err(|_| LOCAL)? };
    if !ip.is_loopback() {
        return Err(LOCAL.into());
    }
    Ok(format!("http://{ip}:{port}"))
}

fn is_local_host(host: &str) -> bool {
    let host = host.to_ascii_lowercase();
    host == "localhost" || host.ends_with(".localhost") || host == "[::1]" || host == "::1" || host.parse::<Ipv4Addr>().is_ok_and(|ip| ip.is_loopback())
}

/// Whether an address as saved or set names another computer.
fn is_remote(address: &str) -> bool {
    let a = address.split_once("://").map_or(address, |(_, rest)| rest);
    let a = a.split('/').next().unwrap_or(a);
    let host = match a.rsplit_once(':') {
        Some((host, port)) if port.parse::<u16>().is_ok() => host,
        _ => a,
    };
    !host.is_empty() && !is_local_host(host)
}

pub fn value<'a>(text: &'a str, key: &str) -> Option<&'a str> {
    text.lines().find_map(|l| l.split_once('=').filter(|(k, _)| *k == key).map(|(_, v)| v.trim_matches('"'))).filter(|v| !v.is_empty())
}

/// An address as compared and shown: without `http://` or a trailing slash. `https://` stays, as it is part of the choice.
fn bare(address: &str) -> &str {
    address.strip_prefix("http://").unwrap_or(address).trim_end_matches('/')
}

/// `running` is the address of the service that opened this window, if one did: the window inherits its environment.
fn view(file: &Path, running: Option<String>) -> Value {
    let text = std::fs::read_to_string(file).unwrap_or_default();
    let saved = value(&text, SHADOWING[0]).or_else(|| value(&text, KEY)).map(bare);
    let effective = saved.unwrap_or(DEFAULT);
    let remote = is_remote(effective) || running.as_deref().is_some_and(is_remote);
    let remote_allowed = value(&text, ALLOW_REMOTE).is_some_and(|v| v.eq_ignore_ascii_case("true"));
    json!({"saved": saved, "effective": effective, "running": running, "remote": remote, "remote_allowed": remote_allowed,
           "file": file.display().to_string()})
}

/// Rewrite the settings file: every line naming one of `drop` goes, `add` is appended, the rest stays as it was. The new
/// file is private to its owner and takes the old one's place in one step.
pub fn rewrite(file: &Path, drop: &[&str], add: &[(&str, &str)]) -> Result<(), String> {
    let failed = |e: std::io::Error| format!("The setting could not be saved: {e}");
    let old = match std::fs::read_to_string(file) {
        Ok(text) => text,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => String::new(),
        Err(e) => return Err(failed(e)), // never replace a file that could not be read
    };
    let mut lines: Vec<String> =
        old.lines().filter(|l| !l.split_once('=').is_some_and(|(k, _)| drop.contains(&k))).map(String::from).collect();
    lines.extend(add.iter().map(|(k, v)| format!("{k}={v}")));
    if let Some(dir) = file.parent() {
        std::fs::create_dir_all(dir).map_err(failed)?;
    }
    let tmp = file.with_extension("env.tmp");
    let _ = std::fs::remove_file(&tmp);
    use std::os::unix::fs::OpenOptionsExt;
    std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(&tmp)
        .and_then(|mut f| f.write_all((lines.join("\n") + "\n").as_bytes()))
        .and_then(|()| std::fs::rename(&tmp, file))
        .map_err(failed)
}

fn save_to(file: &Path, address: &str) -> Result<(), String> {
    let text = std::fs::read_to_string(file).unwrap_or_default();
    let allowed = value(&text, ALLOW_REMOTE).is_some_and(|v| v.eq_ignore_ascii_case("true"));
    let address = parse(address, allowed)?;
    rewrite(file, &[KEY, SHADOWING[0], SHADOWING[1]], &[(KEY, &address)])
}

fn running() -> Option<String> {
    let set = |n: &str| std::env::var(n).ok().filter(|v| !v.is_empty());
    crate::approval::available().then(|| {
        // The planner's address is always on this computer, so a server elsewhere is read from the service's own setting.
        set("DOCKET_INFERENCE_HOST")
            .or_else(|| set("OLLAMA_HOST"))
            .filter(|a| is_remote(a))
            .map(|a| bare(&a).to_string())
            .or_else(|| set("DOCKET_KERNEL_MODEL_ADDR"))
            .unwrap_or_else(|| DEFAULT.into())
    })
}

#[tauri::command]
pub fn endpoint() -> Result<Value, String> {
    let file = file().ok_or(NO_FILE)?;
    Ok(view(&file, running()))
}

#[tauri::command]
pub fn endpoint_save(address: String) -> Result<Value, String> {
    let file = file().ok_or(NO_FILE)?;
    save_to(&file, &address)?;
    Ok(view(&file, running()))
}

/// Whether the service may look things up on the internet. It reads this file at every request, so no restart is needed.
#[tauri::command]
pub fn lookup(set: Option<bool>) -> Result<bool, String> {
    let file = config_dir().ok_or(NO_FILE)?.join("lookup");
    if let Some(on) = set {
        let failed = |e: std::io::Error| format!("The setting could not be saved: {e}");
        if let Some(dir) = file.parent() {
            std::fs::create_dir_all(dir).map_err(failed)?;
        }
        std::fs::write(&file, if on { "on\n" } else { "off\n" }).map_err(failed)?;
    }
    Ok(std::fs::read_to_string(file).is_ok_and(|t| t.trim() == "on"))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Refused whether or not a server elsewhere is allowed.
    const NEVER: [&str; 20] = ["", "10.0.0.5:11434", "example.com:80", "http://192.168.1.2:11434", "http://example.com", "127.0.0.1",
        "127.0.0.1:0", "https://127.0.0.1:1", "https://localhost:1", "https://0.0.0.0", "https://300.1.1.1", "https://a@example.com",
        "https://example.com/x", "https://example.com:0", "127.0.0.1:1/x", "[::1]:11434", "a@127.0.0.1:1", "0.0.0.0:11434",
        "127.0.0.1:1\nEVIL=1", "https://example.com\nEVIL=1"];

    #[test]
    fn only_this_computer_is_accepted_unless_remote_is_allowed() {
        assert_eq!(parse(" http://127.0.0.1:9000/ ", false).unwrap(), "http://127.0.0.1:9000");
        assert_eq!(parse("localhost:11500", false).unwrap(), "http://127.0.0.1:11500");
        for bad in NEVER {
            assert!(parse(bad, false).is_err(), "{bad:?} must be refused");
            assert!(parse(bad, true).is_err(), "{bad:?} must be refused with remote allowed");
        }
        assert!(parse("https://models.example.com", false).unwrap_err().contains("must be on this computer"));
        assert_eq!(parse("https://models.example.com/", true).unwrap(), "https://models.example.com");
        assert_eq!(parse("https://10.0.0.5:8443", true).unwrap(), "https://10.0.0.5:8443");
    }

    #[test]
    fn saving_keeps_the_other_provider_settings_and_never_touches_the_remote_opt_in() {
        use std::os::unix::fs::PermissionsExt;
        let dir = std::env::temp_dir().join(format!("kivon-endpoint-{}", std::process::id()));
        let file = dir.join("docket/provider.env");
        assert_eq!(view(&file, None)["saved"], Value::Null);
        save_to(&file, "127.0.0.1:11500").unwrap();
        assert_eq!(view(&file, None)["saved"], "127.0.0.1:11500");
        assert_eq!(std::fs::metadata(&file).unwrap().permissions().mode() & 0o777, 0o600);
        // Without the opt-in a server elsewhere is refused and the file is left as it was.
        assert!(save_to(&file, "https://models.example.com").is_err());
        assert_eq!(std::fs::read_to_string(&file).unwrap(), "OLLAMA_HOST=http://127.0.0.1:11500\n");
        std::fs::write(&file, "# note\nDOCKET_ALLOW_REMOTE_INFERENCE=true\nDOCKET_GEN_MODEL=m\nOLLAMA_HOST=http://10.0.0.5:1\nDOCKET_INFERENCE_HOST=http://10.0.0.6:1\n").unwrap();
        assert_eq!(view(&file, None)["saved"], "10.0.0.6:1");
        save_to(&file, "localhost:11501").unwrap();
        assert_eq!(std::fs::read_to_string(&file).unwrap(),
                   "# note\nDOCKET_ALLOW_REMOTE_INFERENCE=true\nDOCKET_GEN_MODEL=m\nOLLAMA_HOST=http://127.0.0.1:11501\n");
        assert_eq!(view(&file, None)["remote"], false);
        save_to(&file, "https://models.example.com").unwrap();
        assert_eq!(std::fs::read_to_string(&file).unwrap(),
                   "# note\nDOCKET_ALLOW_REMOTE_INFERENCE=true\nDOCKET_GEN_MODEL=m\nOLLAMA_HOST=https://models.example.com\n");
        let shown = view(&file, None);
        assert_eq!((shown["saved"].as_str(), shown["remote"].as_bool(), shown["remote_allowed"].as_bool()),
                   (Some("https://models.example.com"), Some(true), Some(true)));
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn a_named_file_wins_and_an_isolated_run_has_no_other() {
        let from = |vars: &[(&str, &str)]| file_from(&|n| vars.iter().find(|(k, _)| *k == n).map(|(_, v)| OsString::from(v)));
        assert_eq!(from(&[("HOME", "/h")]), Some("/h/.config/docket/provider.env".into()));
        assert_eq!(from(&[("HOME", "/h"), ("XDG_CONFIG_HOME", "/c")]), Some("/c/docket/provider.env".into()));
        assert_eq!(from(&[("HOME", "/h"), ("DOCKET_ISOLATED", "1")]), None);
        assert_eq!(from(&[("HOME", "/h"), ("DOCKET_ISOLATED", "1"), ("DOCKET_CONFIG_FILE", "/s/p.env")]), Some("/s/p.env".into()));
    }
}
