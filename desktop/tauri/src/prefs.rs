//! What this window remembers: its own choices, kept beside the other Docket settings. Every value is checked on the way
//! in and on the way out, so a hand-edited or damaged file only means the default.
use serde_json::{json, Map, Value};
use std::path::PathBuf;
use std::sync::Mutex;

/// The voices the speech engine ships with.
pub const VOICES: [&str; 10] = ["F1", "F2", "F3", "F4", "F5", "M1", "M2", "M3", "M4", "M5"];
pub const SHORTCUT: &str = "ctrl+alt+space";

/// One writer at a time: the settings and the window's size are saved from different threads.
static WRITING: Mutex<()> = Mutex::new(());

fn file() -> Option<PathBuf> {
    let set = |n: &str| std::env::var_os(n).filter(|v| !v.is_empty()).map(PathBuf::from);
    set("XDG_CONFIG_HOME").or_else(|| set("HOME").map(|h| h.join(".config"))).map(|d| d.join("docket/kivon-window.json"))
}

fn stored() -> Map<String, Value> {
    file().and_then(|p| std::fs::read_to_string(p).ok()).and_then(|t| serde_json::from_str(&t).ok()).unwrap_or_default()
}

/// Whether a value may be kept under this name.
fn valid(key: &str, value: &Value) -> bool {
    let number = |low: f64, high: f64| value.as_f64().is_some_and(|n| (low..=high).contains(&n));
    match key {
        "remember_mode" | "start_voice" | "speak_replies" | "diagnostic_log" | "notify_sound" => value.is_boolean(),
        "shortcut" => value.as_str().is_some_and(|s| s.is_empty() || crate::hotkey::parse(s).is_some()),
        "voice" => value.as_str().is_some_and(|v| VOICES.contains(&v)),
        "speed" => number(0.8, 1.4),
        "volume" => number(0.0, 1.0),
        "zoom" => number(0.7, 2.0),
        _ => false,
    }
}

fn with_defaults(stored: &Map<String, Value>) -> Value {
    let mut out = json!({"shortcut": SHORTCUT, "remember_mode": false, "start_voice": false, "voice": "F1", "speed": 1.0,
                         "volume": 0.8, "speak_replies": true, "diagnostic_log": false, "notify_sound": true, "zoom": 1.0});
    for (key, value) in out.as_object_mut().into_iter().flatten() {
        if let Some(saved) = stored.get(key).filter(|v| valid(key, v)) {
            *value = saved.clone();
        }
    }
    out
}

/// The settings a person can change, each with its saved or default value.
pub fn settings() -> Value {
    with_defaults(&stored())
}

/// Something this window noted for itself (not a setting): the last listening mode, the window's size.
pub fn noted(key: &str) -> Value {
    stored().remove(key).unwrap_or(Value::Null)
}

fn write(change: impl FnOnce(&mut Map<String, Value>)) -> Result<(), String> {
    let _one = WRITING.lock().unwrap_or_else(std::sync::PoisonError::into_inner);
    let file = file().ok_or("There is no configuration folder to keep the settings in.")?;
    let failed = |e: std::io::Error| format!("The setting could not be saved: {e}");
    let mut all = stored();
    change(&mut all);
    if let Some(dir) = file.parent() {
        std::fs::create_dir_all(dir).map_err(failed)?;
    }
    let tmp = file.with_extension("json.tmp");
    std::fs::write(&tmp, Value::Object(all).to_string()).and_then(|()| std::fs::rename(&tmp, &file)).map_err(failed)
}

pub fn note(key: &str, value: Value) {
    if let Err(e) = write(|all| {
        all.insert(key.to_string(), value);
    }) {
        eprintln!("docket: {e}");
    }
}

/// Keep the named settings. Nothing is saved unless every one of them is acceptable.
pub fn save(changes: &Map<String, Value>) -> Result<(), String> {
    if let Some((key, _)) = changes.iter().find(|(k, v)| !valid(k, v)) {
        let key: String = key.chars().filter(char::is_ascii_alphanumeric).take(40).collect();
        return Err(format!("That is not a value for the setting \"{key}\"."));
    }
    write(|all| all.extend(changes.clone()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_setting_outside_its_range_is_the_default() {
        let stored = json!({"volume": 7, "voice": "F1; rm", "speed": 1.2, "start_voice": "yes", "shortcut": "", "other": 1});
        let out = with_defaults(stored.as_object().unwrap());
        assert_eq!((&out["volume"], &out["voice"], &out["speed"], &out["start_voice"]), (&json!(0.8), &json!("F1"), &json!(1.2), &json!(false)));
        assert_eq!(out["shortcut"], "");
        assert!(out.get("other").is_none());
        assert!(!valid("mode", &json!("wake")), "what the window notes for itself cannot be set by the page");
    }
}
