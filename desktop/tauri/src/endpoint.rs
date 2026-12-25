//! The model endpoint setting. It is kept in `<config>/docket/provider.env`, the file `docket-provider` writes and the
//! packaged launchers read, so it applies when the service next starts. The rule is the daemon's: this computer only.
//! `DOCKET_ALLOW_REMOTE_INFERENCE` is never written or removed here; a remote server stays a `docket-provider` decision.
use serde_json::{json, Value};
use std::io::Write;
use std::net::{Ipv4Addr, SocketAddr};
use std::path::{Path, PathBuf};

/// What the daemon and the launchers use when nothing says otherwise.
const DEFAULT: &str = "127.0.0.1:11434";
const KEY: &str = "OLLAMA_HOST";
/// Other names that would win over `OLLAMA_HOST`; a choice made here replaces them.
const SHADOWING: [&str; 2] = ["DOCKET_INFERENCE_HOST", "DOCKET_KERNEL_MODEL_ADDR"];

fn file() -> Option<PathBuf> {
    let set = |n: &str| std::env::var_os(n).filter(|v| !v.is_empty()).map(PathBuf::from);
    let base = set("XDG_CONFIG_HOME").or_else(|| set("HOME").map(|h| h.join(".config")))?;
    Some(base.join("docket/provider.env"))
}

/// `host:port` or `http://host:port`, where the host is `localhost` or an IPv4 loopback address. No name is looked up.
pub fn parse(text: &str) -> Result<SocketAddr, String> {
    const FORM: &str = "Use the form host:port, for example 127.0.0.1:11434.";
    const LOCAL: &str = "The model endpoint must be on this computer (127.0.0.1 or localhost): your documents are sent to it.";
    let t = text.trim();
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
    Ok(SocketAddr::new(ip.into(), port))
}

fn value<'a>(text: &'a str, key: &str) -> Option<&'a str> {
    text.lines().find_map(|l| l.split_once('=').filter(|(k, _)| *k == key).map(|(_, v)| v.trim_matches('"'))).filter(|v| !v.is_empty())
}

/// An address as compared and shown: without the scheme or a trailing slash.
fn bare(address: &str) -> &str {
    let a = address.split_once("://").map_or(address, |(_, rest)| rest);
    a.trim_end_matches('/')
}

/// `running` is the address of the service that opened this window, if one did: the window inherits its environment.
fn view(file: &Path, running: Option<String>) -> Value {
    let text = std::fs::read_to_string(file).unwrap_or_default();
    let saved = value(&text, KEY).map(bare);
    json!({"saved": saved, "effective": saved.unwrap_or(DEFAULT), "running": running, "file": file.display().to_string()})
}

fn save_to(file: &Path, address: SocketAddr) -> Result<(), String> {
    let failed = |e: std::io::Error| format!("The setting could not be saved: {e}");
    let old = match std::fs::read_to_string(file) {
        Ok(text) => text,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => String::new(),
        Err(e) => return Err(failed(e)), // never replace a file that could not be read
    };
    let mut lines: Vec<String> = old
        .lines()
        .filter(|l| !l.split_once('=').is_some_and(|(k, _)| k == KEY || SHADOWING.contains(&k)))
        .map(String::from)
        .collect();
    lines.push(format!("{KEY}=http://{address}"));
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

fn running() -> Option<String> {
    crate::approval::available().then(|| std::env::var("DOCKET_KERNEL_MODEL_ADDR").ok().filter(|v| !v.is_empty()).unwrap_or_else(|| DEFAULT.into()))
}

#[tauri::command]
pub fn endpoint() -> Result<Value, String> {
    let file = file().ok_or("There is no configuration folder to keep the setting in.")?;
    Ok(view(&file, running()))
}

#[tauri::command]
pub fn endpoint_save(address: String) -> Result<Value, String> {
    let address = parse(&address)?;
    let file = file().ok_or("There is no configuration folder to keep the setting in.")?;
    save_to(&file, address)?;
    Ok(view(&file, running()))
}

/// Whether the service may look things up on the internet. It reads this file at every request, so no restart is needed.
#[tauri::command]
pub fn lookup(set: Option<bool>) -> Result<bool, String> {
    let file = file().ok_or("There is no configuration folder to keep the setting in.")?.with_file_name("lookup");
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

    #[test]
    fn only_this_computer_is_accepted() {
        assert_eq!(parse(" http://127.0.0.1:9000/ ").unwrap().to_string(), "127.0.0.1:9000");
        assert_eq!(parse("localhost:11500").unwrap().to_string(), "127.0.0.1:11500");
        for bad in ["", "10.0.0.5:11434", "example.com:80", "http://192.168.1.2:11434", "127.0.0.1", "127.0.0.1:0",
                    "https://127.0.0.1:1", "127.0.0.1:1/x", "[::1]:11434", "a@127.0.0.1:1", "0.0.0.0:11434", "127.0.0.1:1\nEVIL=1"] {
            assert!(parse(bad).is_err(), "{bad:?} must be refused");
        }
    }

    #[test]
    fn saving_keeps_the_other_provider_settings_and_never_touches_the_remote_opt_in() {
        let dir = std::env::temp_dir().join(format!("kivon-endpoint-{}", std::process::id()));
        let file = dir.join("docket/provider.env");
        assert_eq!(view(&file, None)["saved"], Value::Null);
        save_to(&file, parse("127.0.0.1:11500").unwrap()).unwrap();
        assert_eq!(view(&file, None)["saved"], "127.0.0.1:11500");
        std::fs::write(&file, "# note\nDOCKET_ALLOW_REMOTE_INFERENCE=true\nDOCKET_GEN_MODEL=m\nOLLAMA_HOST=http://10.0.0.5:1\nDOCKET_INFERENCE_HOST=http://10.0.0.6:1\n").unwrap();
        save_to(&file, parse("localhost:11501").unwrap()).unwrap();
        assert_eq!(std::fs::read_to_string(&file).unwrap(),
                   "# note\nDOCKET_ALLOW_REMOTE_INFERENCE=true\nDOCKET_GEN_MODEL=m\nOLLAMA_HOST=http://127.0.0.1:11501\n");
        let _ = std::fs::remove_dir_all(&dir);
    }
}
