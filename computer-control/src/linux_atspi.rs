//! Real Linux backend (AT-SPI), disabled unless configured explicitly. Accessibility actions only: no synthetic pointer or
//! keyboard events, no XTEST, no portal bypass. It talks to a fixed helper (`helper/atspi_helper.py`, embedded) over a pipe,
//! with a cleared environment containing only the disposable display and the disposable session bus.
//!
//! Safety gates (all checked in `LinuxConfig::from_env`, fail closed):
//! * `DOCKET_COMPUTER_DISPOSABLE=1` must acknowledge that the display and bus are disposable test ones;
//! * `DOCKET_COMPUTER_DISPLAY` must be `:N` with N >= 10 (never the usual `:0`/`:1` desktop) and differ from the ambient `DISPLAY`;
//! * `DOCKET_COMPUTER_DBUS` must be given and differ from the ambient `DBUS_SESSION_BUS_ADDRESS` (the user's bus is never used);
//! * `XDG_SESSION_TYPE=wayland` does not change this: only accessibility actions exist, nothing is injected.
use crate::atspi_shape::from_atspi_json;
use crate::contract::*;
use crate::exec::{Backend, BackendError};
use serde_json::{json, Value};
use std::io::{Read, Write};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

const HELPER: &str = include_str!("../helper/atspi_helper.py");
const CALL_TIMEOUT: Duration = Duration::from_secs(10);
const MAX_OUT: usize = 4 << 20;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LinuxConfig {
    pub display: String,
    pub dbus: String,
    pub python: String,
    /// Only these accessible applications are observed (empty: every application on the disposable bus).
    pub apps: Vec<String>,
}

fn display_number(d: &str) -> Option<u32> {
    d.strip_prefix(':')?.split('.').next()?.parse().ok()
}

/// The display an ambient `DISPLAY` names, however it is spelled (`:1`, `:1.0`, `localhost:1`, `unix:1`).
fn ambient_display_number(d: &str) -> Option<u32> {
    d.rsplit_once(':')?.1.split('.').next()?.parse().ok()
}

/// What a bus address reaches.
#[derive(Debug, PartialEq, Eq)]
enum Bus {
    /// A socket file that exists, by device and inode.
    Node(u64, u64),
    Path(std::path::PathBuf),
    Abstract(Vec<u8>),
}

/// `%XX` in an address value.
fn unescape(value: &str) -> Vec<u8> {
    let bytes = value.as_bytes();
    let (mut out, mut i) = (Vec::new(), 0);
    while i < bytes.len() {
        let hex = |b: &u8| (*b as char).to_digit(16);
        match (
            bytes[i],
            bytes.get(i + 1).and_then(hex),
            bytes.get(i + 2).and_then(hex),
        ) {
            (b'%', Some(high), Some(low)) => {
                out.push((high * 16 + low) as u8);
                i += 3;
            }
            (byte, ..) => {
                out.push(byte);
                i += 1;
            }
        }
    }
    out
}

fn socket_at(path: std::path::PathBuf) -> Bus {
    use std::os::unix::fs::MetadataExt;
    match std::fs::metadata(&path) {
        Ok(meta) => Bus::Node(meta.dev(), meta.ino()),
        Err(_) => Bus::Path(path.components().collect()),
    }
}

/// The unix sockets a bus address list reaches. `None` for one that cannot be told (`autolaunch:`, `tcp:` and others).
fn buses(address: &str) -> Option<Vec<Bus>> {
    use std::os::unix::ffi::OsStringExt;
    address
        .split(';')
        .filter(|a| !a.is_empty())
        .map(|one| {
            let keys = one.strip_prefix("unix:")?;
            keys.split(',').find_map(|pair| {
                let (key, value) = pair.split_once('=')?;
                match key {
                    "path" => Some(socket_at(
                        std::ffi::OsString::from_vec(unescape(value)).into(),
                    )),
                    "abstract" => Some(Bus::Abstract(unescape(value))),
                    _ => None,
                }
            })
        })
        .collect()
}

/// The user's own systemd session bus, whatever the environment says.
fn user_bus() -> Option<Bus> {
    use std::os::unix::fs::MetadataExt;
    let uid = std::fs::metadata("/proc/self").ok()?.uid();
    Some(socket_at(format!("/run/user/{uid}/bus").into()))
}

impl LinuxConfig {
    pub fn validate(
        display: &str,
        dbus: &str,
        disposable: bool,
        ambient_display: Option<&str>,
        ambient_dbus: Option<&str>,
        python: &str,
        apps: &str,
    ) -> Result<Self, String> {
        if !disposable {
            return Err("linux-atspi needs DOCKET_COMPUTER_DISPOSABLE=1: it may only run against a disposable display and session bus".into());
        }
        match display_number(display) {
            Some(n) if n >= 10 => {}
            _ => return Err(format!("DOCKET_COMPUTER_DISPLAY={display:?}: must be a private display `:N` with N >= 10, never the desktop display")),
        }
        if ambient_display.and_then(ambient_display_number) == display_number(display) {
            return Err("DOCKET_COMPUTER_DISPLAY equals the ambient DISPLAY: refused".into());
        }
        if dbus.trim().is_empty() {
            return Err("DOCKET_COMPUTER_DBUS must name the disposable session bus".into());
        }
        let Some(chosen) = buses(dbus).filter(|b| !b.is_empty()) else {
            return Err("DOCKET_COMPUTER_DBUS must be a unix: socket address".into());
        };
        let mut desktop: Vec<Bus> = ambient_dbus.and_then(buses).unwrap_or_default();
        desktop.extend(user_bus());
        if ambient_dbus.is_some_and(|a| a == dbus) || chosen.iter().any(|b| desktop.contains(b)) {
            return Err("DOCKET_COMPUTER_DBUS equals the ambient session bus: refused".into());
        }
        if dbus.contains('\n') || display.contains('\n') {
            return Err("control character in display or bus".into());
        }
        Ok(LinuxConfig {
            display: display.into(),
            dbus: dbus.into(),
            python: python.into(),
            apps: apps
                .split(',')
                .map(|s| s.trim().to_string())
                .filter(|s| !s.is_empty())
                .collect(),
        })
    }

    pub fn from_env() -> Result<Self, String> {
        let get = |k: &str| std::env::var(k).ok().filter(|v| !v.trim().is_empty());
        Self::validate(
            &get("DOCKET_COMPUTER_DISPLAY")
                .ok_or("DOCKET_COMPUTER_DISPLAY is required for linux-atspi")?,
            &get("DOCKET_COMPUTER_DBUS")
                .ok_or("DOCKET_COMPUTER_DBUS is required for linux-atspi")?,
            get("DOCKET_COMPUTER_DISPOSABLE").as_deref() == Some("1"),
            get("DISPLAY").as_deref(),
            get("DBUS_SESSION_BUS_ADDRESS").as_deref(),
            &get("DOCKET_COMPUTER_PYTHON").unwrap_or_else(|| "/usr/bin/python3".into()),
            &get("DOCKET_COMPUTER_APPS").unwrap_or_default(),
        )
    }
}

/// Role names the helper may accept for each contract role.
fn role_names(r: Role) -> Vec<&'static str> {
    match r {
        Role::Window => vec!["frame", "window"],
        Role::Dialog => vec!["dialog", "alert", "file chooser"],
        Role::Button => vec!["push button", "button"],
        Role::TextField => vec!["text", "entry"],
        Role::PasswordField | Role::Unknown => vec![],
        Role::Label => vec!["label"],
        Role::Checkbox => vec!["check box"],
        Role::List => vec!["list", "list box"],
        Role::ListItem => vec!["list item"],
        Role::MenuItem => vec!["menu item"],
    }
}

/// Shared by the backend and whoever holds the session: once revoked, no input is delivered until the next selection.
#[derive(Debug, Clone, Default)]
pub struct Revocation(Arc<AtomicBool>);
impl Revocation {
    pub fn revoke(&self) {
        self.0.store(true, Ordering::SeqCst)
    }
    pub fn grant(&self) {
        self.0.store(false, Ordering::SeqCst)
    }
    pub fn revoked(&self) -> bool {
        self.0.load(Ordering::SeqCst)
    }
}

pub struct LinuxAtspi {
    cfg: LinuxConfig,
    start: Instant,
    n: AtomicU64,
    revocation: Revocation,
    /// Per node of the last observation, the names of its window and containers, outermost first.
    lineage: std::collections::HashMap<String, Vec<String>>,
}

impl LinuxAtspi {
    pub fn new(cfg: LinuxConfig, revocation: Revocation) -> Self {
        LinuxAtspi {
            cfg,
            start: Instant::now(),
            n: AtomicU64::new(0),
            revocation,
            lineage: Default::default(),
        }
    }

    fn call(&self, mode: &str, req: &Value) -> Result<Value, BackendError> {
        let mut child = Command::new(&self.cfg.python)
            .args(["-I", "-c", HELPER, mode])
            .env_clear()
            .env("DISPLAY", &self.cfg.display)
            .env("DBUS_SESSION_BUS_ADDRESS", &self.cfg.dbus)
            .env("NO_AT_BRIDGE", "0")
            .env("GIO_USE_VFS", "local")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .map_err(|e| BackendError(format!("helper did not start: {e}")))?;
        child
            .stdin
            .take()
            .ok_or_else(|| BackendError("no stdin".into()))?
            .write_all(req.to_string().as_bytes())
            .map_err(|e| BackendError(e.to_string()))?;
        let mut out = child
            .stdout
            .take()
            .ok_or_else(|| BackendError("no stdout".into()))?;
        let reader = std::thread::spawn(move || {
            let mut buf = Vec::new();
            let _ = (&mut out).take(MAX_OUT as u64).read_to_end(&mut buf);
            buf
        });
        let t0 = Instant::now();
        loop {
            match child.try_wait() {
                Ok(Some(_)) => break,
                Ok(None) if t0.elapsed() > CALL_TIMEOUT => {
                    let _ = child.kill();
                    let _ = child.wait();
                    return Err(BackendError("helper timed out".into()));
                }
                Ok(None) => std::thread::sleep(Duration::from_millis(10)),
                Err(e) => return Err(BackendError(e.to_string())),
            }
        }
        let buf = reader
            .join()
            .map_err(|_| BackendError("reader failed".into()))?;
        serde_json::from_slice(&buf)
            .map_err(|e| BackendError(format!("helper output unreadable: {e}")))
    }
}

pub fn snapshot_from_helper(id: &str, v: &Value) -> Result<Snapshot, BackendError> {
    if v["ok"] != json!(true) {
        return Err(BackendError(
            v["error"].as_str().unwrap_or("observe failed").to_string(),
        ));
    }
    let mut roots = Vec::new();
    for app in v["apps"].as_array().map(|a| a.as_slice()).unwrap_or(&[]) {
        let s = from_atspi_json(id, &app.to_string()).map_err(|e| BackendError(e.0))?;
        roots.extend(s.roots);
    }
    Ok(Snapshot::new(id, roots))
}

fn remember_lineage(
    into: &mut std::collections::HashMap<String, Vec<String>>,
    nodes: &[UiNode],
    above: &mut Vec<String>,
) {
    for node in nodes {
        into.insert(node.id.clone(), above.clone());
        above.push(node.name.clone());
        remember_lineage(into, &node.children, above);
        above.pop();
    }
}

impl Backend for LinuxAtspi {
    fn observe(&mut self) -> Result<Snapshot, BackendError> {
        let v = self.call("observe", &json!({"apps": self.cfg.apps}))?;
        let id = format!("atspi-{}", self.n.fetch_add(1, Ordering::SeqCst) + 1);
        let snapshot = snapshot_from_helper(&id, &v)?;
        self.lineage.clear();
        remember_lineage(&mut self.lineage, &snapshot.roots, &mut Vec::new());
        Ok(snapshot)
    }

    fn perform(&mut self, action: &Action) -> Result<(), BackendError> {
        // Revocation withdraws the right to deliver input. Observation alone stays possible (listing windows for a new choice).
        if self.revocation.revoked() {
            return Err(BackendError("session revoked".into()));
        }
        let (op, t, extra) = match action {
            Action::Wait { ms } => {
                self.sleep_ms((*ms).min(5000));
                return Ok(());
            }
            Action::Click { target } => ("click", target, json!({})),
            Action::Focus { target } => ("focus", target, json!({})),
            Action::SelectItem { target } => ("select_item", target, json!({})),
            Action::TypeText { target, text } => ("type_text", target, json!({"text": text})),
            Action::Scroll { target, dy } => ("scroll", target, json!({"dy": dy})),
            Action::DoubleClick { .. } => {
                return Err(BackendError(
                    "double_click is not supported by the accessibility backend".into(),
                ))
            }
            Action::Key { .. } => {
                return Err(BackendError(
                    "key input would be synthetic keyboard injection: not supported".into(),
                ))
            }
        };
        let names = role_names(t.role);
        if names.is_empty() {
            return Err(BackendError("role is not targetable".into()));
        }
        let Some(ancestors) = self.lineage.get(&t.node_id) else {
            return Err(BackendError(
                "target was not in the last observation".into(),
            ));
        };
        let mut req = json!({"op": op, "path": t.node_id, "roles": names, "name": t.name, "ancestors": ancestors});
        if let (Some(o), Some(e)) = (req.as_object_mut(), extra.as_object()) {
            o.extend(e.clone());
        }
        let v = self.call("perform", &req)?;
        if v["ok"] == json!(true) {
            Ok(())
        } else {
            Err(BackendError(
                v["error"].as_str().unwrap_or("perform failed").to_string(),
            ))
        }
    }

    fn sleep_ms(&mut self, ms: u64) {
        std::thread::sleep(Duration::from_millis(ms));
    }

    fn now_ms(&self) -> u64 {
        self.start.elapsed().as_millis() as u64
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn v(
        display: &str,
        dbus: &str,
        disp: bool,
        ad: Option<&str>,
        ab: Option<&str>,
    ) -> Result<LinuxConfig, String> {
        LinuxConfig::validate(display, dbus, disp, ad, ab, "/usr/bin/python3", "")
    }
    #[test]
    fn config_gates_fail_closed() {
        assert!(v(
            ":77",
            "unix:path=/tmp/x",
            true,
            Some(":0"),
            Some("unix:path=/run/user/1000/bus")
        )
        .is_ok());
        assert!(v(":77", "unix:path=/tmp/x", false, None, None).is_err());
        assert!(v(":0", "unix:path=/tmp/x", true, None, None).is_err());
        assert!(v(":1", "unix:path=/tmp/x", true, None, None).is_err());
        assert!(v("wayland-0", "unix:path=/tmp/x", true, None, None).is_err());
        assert!(v(":77", "", true, None, None).is_err());
        assert!(v(
            ":77",
            "unix:path=/run/user/1000/bus",
            true,
            None,
            Some("unix:path=/run/user/1000/bus")
        )
        .is_err());
        assert!(v(":77", "unix:path=/tmp/x", true, Some(":77"), None).is_err());
    }
    #[test]
    fn another_spelling_of_the_desktop_is_still_the_desktop() {
        let ok = "unix:path=/tmp/disposable";
        for ambient in [":77", ":77.0", "localhost:77", "unix:77.1"] {
            assert!(
                v(":77", ok, true, Some(ambient), None).is_err(),
                "{ambient}"
            );
        }
        assert!(v(":77.0", ok, true, Some(":77"), None).is_err());
        let dir = std::env::temp_dir().join(format!("docket-bus-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let socket = dir.join("bus");
        std::fs::write(&socket, "").unwrap();
        let ambient = format!("unix:path={},guid=abc", socket.display());
        let link = dir.join("other-name");
        let _ = std::os::unix::fs::symlink(&socket, &link);
        for spelled in [
            format!("unix:path={}", socket.display()),
            format!("unix:path={}", link.display()),
            format!("unix:guid=xyz,path={}/./bus", dir.display()),
            format!("unix:path={}/%62us", dir.display()),
            format!("unix:path=/tmp/fine;unix:path={}", socket.display()),
        ] {
            assert!(
                v(":77", &spelled, true, None, Some(&ambient)).is_err(),
                "{spelled}"
            );
        }
        assert!(v(":77", ok, true, None, Some(&ambient)).is_ok());
        for unknown in ["autolaunch:", "tcp:host=localhost,port=1"] {
            assert!(v(":77", unknown, true, None, None).is_err());
        }
        std::fs::remove_dir_all(&dir).unwrap();
    }
    #[test]
    fn helper_output_becomes_snapshot_and_fails_closed() {
        let ok = json!({"ok": true, "apps": [{"app": "demo", "windows": [{"path": "0/0", "role": "frame", "name": "W", "states": ["enabled","sensitive","showing","visible"], "children": [
            {"path": "0/0/0", "role": "push button", "name": "Save", "states": ["enabled","sensitive","showing","visible"], "children": []},
            {"path": "0/0/1", "role": "password text", "name": "Pw", "states": ["enabled","sensitive","showing","visible","editable"], "text": "x", "children": []}]}]}]});
        let s = snapshot_from_helper("a", &ok).unwrap();
        assert_eq!(s.roots[0].children[0].role, Role::Button);
        assert!(s.roots[0].children[1].secret);
        assert!(snapshot_from_helper("a", &json!({"ok": false, "error": "no bus"})).is_err());
        assert!(snapshot_from_helper("a", &json!({"apps": []})).is_err());
    }
    #[test]
    fn unsupported_and_revoked_never_reach_the_helper() {
        let rev = Revocation::default();
        let cfg = v(":77", "unix:path=/nonexistent", true, None, None).unwrap();
        let mut b = LinuxAtspi::new(
            LinuxConfig {
                python: "/nonexistent/python".into(),
                ..cfg
            },
            rev.clone(),
        );
        let t = Target {
            node_id: "0/0".into(),
            role: Role::Button,
            name: "x".into(),
            snapshot_hash: "h".into(),
        };
        assert!(b
            .perform(&Action::Key {
                target: t.clone(),
                key: "enter".into()
            })
            .unwrap_err()
            .0
            .contains("synthetic"));
        assert!(b
            .perform(&Action::DoubleClick { target: t.clone() })
            .is_err());
        rev.revoke();
        assert_eq!(
            b.perform(&Action::Click { target: t }).unwrap_err().0,
            "session revoked"
        );
        assert_eq!(
            b.perform(&Action::Wait { ms: 0 }).unwrap_err().0,
            "session revoked"
        );
    }
}
