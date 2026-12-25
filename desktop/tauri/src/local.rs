//! Things on this computer the window shows or asks for: adding documents, the voice program's listening state, and whether
//! the models are installed. The web view names no path, file or command line: files are chosen in a native dialog, voice
//! commands come from a closed list, and the one program run here has fixed arguments.
use crate::daemon;
use serde_json::{json, Value};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

// ------------------------------------------------------------------------------------------------------------- import

/// One chooser at a time.
static CHOOSING: AtomicBool = AtomicBool::new(false);

/// What the worker reads. The daemon still validates every file; "All files" is there so a refusal can be explained by it.
const DOCUMENTS: [&str; 9] = ["pdf", "docx", "pptx", "xlsx", "csv", "txt", "md", "html", "eml"];

fn chooser(parent: Option<&gtk::ApplicationWindow>, answer: mpsc::Sender<Vec<PathBuf>>) {
    use gtk::prelude::*;
    let dialog = gtk::FileChooserDialog::new(Some("Docket: add documents"), parent, gtk::FileChooserAction::Open);
    dialog.add_button("Cancel", gtk::ResponseType::Cancel);
    dialog.add_button("Add", gtk::ResponseType::Accept);
    dialog.set_default_response(gtk::ResponseType::Accept);
    dialog.set_modal(true);
    dialog.set_select_multiple(true);
    dialog.set_local_only(true);
    let documents = gtk::FileFilter::new();
    documents.set_name(Some("Documents"));
    for ext in DOCUMENTS {
        documents.add_pattern(&format!("*.{ext}"));
        documents.add_pattern(&format!("*.{}", ext.to_uppercase()));
    }
    dialog.add_filter(documents);
    let all = gtk::FileFilter::new();
    all.set_name(Some("All files"));
    all.add_pattern("*");
    dialog.add_filter(all);
    dialog.connect_response(move |d, response| {
        let files = if response == gtk::ResponseType::Accept { d.filenames() } else { Vec::new() };
        let _ = answer.send(files);
        // SAFETY: the dialog is owned here and used no further.
        unsafe { d.destroy() };
    });
    dialog.show_all();
}

/// The files as the daemon takes them, or a sentence saying why not.
fn chosen(files: Vec<PathBuf>) -> Result<Vec<String>, String> {
    if files.len() > 200 {
        return Err("Choose at most 200 files at a time.".into());
    }
    files
        .into_iter()
        .map(|f| if f.is_absolute() { f.into_os_string().into_string().map_err(|_| "A chosen file's name is not readable text; rename it first.".to_string()) } else { Err("Only files on this computer can be added.".into()) })
        .collect()
}

#[tauri::command]
pub async fn import_choose(handle: tauri::AppHandle, app: tauri::State<'_, crate::App>) -> Result<Value, String> {
    use tauri::Manager;
    if CHOOSING.swap(true, Ordering::SeqCst) {
        return Err("The file chooser is already open.".into());
    }
    let socket = app.socket.clone();
    let out = crate::work(move || {
        let (tx, rx) = mpsc::channel();
        let open = handle.clone();
        handle
            .run_on_main_thread(move || chooser(open.get_webview_window("main").and_then(|w| w.gtk_window().ok()).as_ref(), tx))
            .map_err(|_| "The file chooser could not be opened.".to_string())?;
        let paths = chosen(rx.recv().unwrap_or_default())?;
        if paths.is_empty() {
            return Ok(json!({"cancelled": true}));
        }
        daemon::call(&socket, "POST", "/v1/imports", Some(&json!({"paths": paths})))
    })
    .await;
    CHOOSING.store(false, Ordering::SeqCst);
    out
}

#[tauri::command]
pub async fn import_status(app: tauri::State<'_, crate::App>, id: String) -> Result<Value, String> {
    let path = format!("/v1/imports/{}", daemon::id(&id)?);
    crate::request(app, "GET", path, None).await
}

#[tauri::command]
pub async fn import_cancel(app: tauri::State<'_, crate::App>, id: String) -> Result<Value, String> {
    let path = format!("/v1/imports/{}/cancel", daemon::id(&id)?);
    crate::request(app, "POST", path, None).await
}

// -------------------------------------------------------------------------------------------------------------- voice
// The interface is voice/LISTENING.md, version 1: a state file the voice program replaces and a control file it
// reads appended lines from.

const STATES: [&str; 7] = ["disabled", "standby", "activated", "processing", "speaking", "interrupting", "cancelled"];
const MODES: [&str; 4] = ["wake", "ptt", "continuous", "off"];
/// Everything this window can tell the voice program. There is nothing here that approves anything.
const COMMANDS: [&str; 9] = ["mode wake", "mode ptt", "mode continuous", "mode off", "ptt start", "ptt end", "x", "1", "2"];
const STALE_MS: u64 = 6000;

fn set(name: &str) -> Option<PathBuf> {
    std::env::var_os(name).filter(|v| !v.is_empty()).map(PathBuf::from)
}

/// The launcher's defaults, unless the environment names the file.
pub fn voice_file(variable: &str, name: &str) -> Option<PathBuf> {
    set(variable).or_else(|| {
        set("XDG_RUNTIME_DIR")
            .map(|d| d.join("docket"))
            .or_else(|| set("XDG_DATA_HOME").or_else(|| set("HOME").map(|h| h.join(".local/share"))).map(|d| d.join("docket/run")))
            .map(|d| d.join(name))
    })
}

/// What the state file says, only if a running voice program wrote it recently. Anything else is "not running".
fn read_state(text: &str, now_ms: u64, alive: impl Fn(u64) -> bool) -> Value {
    let stopped = json!({"running": false});
    let Ok(v) = serde_json::from_str::<Value>(text) else { return stopped };
    let (Some(state), Some(mode), Some(pid), Some(updated)) = (v["state"].as_str(), v["mode"].as_str(), v["pid"].as_u64(), v["updated_ms"].as_u64()) else {
        return stopped;
    };
    if v["version"].as_u64() != Some(1) || !STATES.contains(&state) || !MODES.contains(&mode) || now_ms.saturating_sub(updated) > STALE_MS || !alive(pid) {
        return stopped;
    }
    let mut out = json!({"running": true, "state": state, "mode": mode, "continuous_remaining_s": v["continuous_remaining_s"].as_u64()});
    telemetry(&v, &mut out);
    out
}

/// The audio telemetry of a current runtime, value by value: flags, bounded levels, closed words and a short sentence.
fn telemetry(v: &Value, out: &mut Value) {
    if let Some(capture) = v["capture"].as_bool() {
        out["capture"] = json!(capture);
    }
    for key in ["level_db", "output_db"] {
        if let Some(db) = v[key].as_f64() {
            out[key] = json!(db.clamp(-120.0, 0.0));
        }
    }
    if let Some(partial) = v["partial"].as_str() {
        out["partial"] = json!(partial.chars().take(300).collect::<String>());
    }
    if let Some(proposed) = v["asking"]["proposed"].as_str() {
        let short = |t: &str| t.chars().take(300).collect::<String>();
        out["asking"] = json!({"proposed": short(proposed), "other": v["asking"]["other"].as_str().map(short)});
    }
    if let Some(phase) = v["phase"].as_str().filter(|p| ["speech", "transcribing"].contains(p)) {
        out["phase"] = json!(phase);
    }
    if let (Some(at), Some(outcome), Some(text)) = (v["heard"]["at"].as_u64(), v["heard"]["outcome"].as_str(), v["heard"]["text"].as_str()) {
        if ["taken", "not_addressed", "no_speech"].contains(&outcome) {
            out["heard"] = json!({"at": at, "outcome": outcome, "text": text.chars().take(300).collect::<String>()});
        }
    }
    if let (Some(code), Some(message)) = (v["error"]["code"].as_str(), v["error"]["message"].as_str()) {
        let code = ["silent", "no_audio", "device_lost", "turn_failed"].iter().find(|c| **c == code).copied().unwrap_or("audio");
        out["error"] = json!({"code": code, "message": message.chars().take(300).collect::<String>()});
    }
}

pub fn current_state() -> Value {
    let text = voice_file("DOCKET_VOICE_STATE", "voice-state.json")
        .and_then(|p| std::fs::File::open(p).ok())
        .and_then(|f| {
            let mut text = String::new();
            f.take(8192).read_to_string(&mut text).ok().map(|_| text)
        })
        .unwrap_or_default();
    let now = SystemTime::now().duration_since(UNIX_EPOCH).map_or(0, |d| d.as_millis() as u64);
    read_state(&text, now, |pid| pid > 0 && Path::new(&format!("/proc/{pid}")).exists())
}

#[tauri::command]
pub fn voice_state() -> Value {
    let mut state = current_state();
    let life = crate::voice::lifecycle();
    state["started_here"] = life["started_here"].clone();
    if state["running"] != json!(true) {
        state["starting"] = life["started_here"].clone();
        state["problem"] = life["problem"].clone();
    }
    state
}

/// Append one line. The file is the voice program's: it is never created or truncated here.
fn append(control: &Path, line: &str) -> std::io::Result<()> {
    use std::os::unix::fs::OpenOptionsExt;
    let mut file = std::fs::OpenOptions::new().append(true).custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK).open(control)?;
    if !file.metadata()?.is_file() {
        return Err(std::io::Error::other("not a regular file"));
    }
    file.write_all(format!("{line}\n").as_bytes())
}

/// The desktop's own notification, for something that came due. The text is passed as one argument, never to a shell.
#[tauri::command]
pub fn notify(text: String) -> Result<(), String> {
    let program = ["/usr/bin/notify-send", "/bin/notify-send"].into_iter().find(|p| Path::new(p).is_file()).ok_or("This computer has no notification program.")?;
    let body: String = text.chars().filter(|c| !c.is_control()).take(300).collect::<String>().replace('&', "&amp;").replace('<', "&lt;");
    let mut child = std::process::Command::new(program).args(["--app-name=Kivon", "--urgency=critical", "--", "Kivon", &body]).spawn().map_err(|e| format!("The notification could not be shown: {e}"))?;
    std::thread::spawn(move || child.wait());
    Ok(())
}

#[tauri::command]
pub fn voice_command(command: String) -> Result<(), String> {
    let line = COMMANDS.iter().find(|c| **c == command).ok_or("That is not a voice command.")?;
    if current_state()["running"] != json!(true) {
        return Err("Voice is not running.".into());
    }
    let control = voice_file("DOCKET_VOICE_CONTROL", "voice-control").ok_or("There is no place for the voice controls.")?;
    append(&control, line).map_err(|e| format!("The voice program could not be told: {e}"))
}

// ---------------------------------------------------------------------------------------------------------- readiness

/// The installed command line, else the one on the search path.
fn docket() -> PathBuf {
    set("DOCKET_PREFIX").map(|p| p.join("bin/docket")).filter(|p| p.is_file()).unwrap_or_else(|| PathBuf::from("docket"))
}

fn models_list(program: &Path, limit: Duration) -> Result<Value, String> {
    let failed = || "The model check could not be run. In a terminal: docket models list".to_string();
    let mut child = std::process::Command::new(program)
        .args(["models", "list", "--json"])
        .stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::null())
        .spawn()
        .map_err(|_| failed())?;
    let pipe = child.stdout.take().ok_or_else(failed)?;
    let reader = std::thread::spawn(move || {
        let mut text = String::new();
        let _ = pipe.take(4 << 20).read_to_string(&mut text);
        text
    });
    let end = Instant::now() + limit;
    while child.try_wait().map_err(|_| failed())?.is_none() {
        if Instant::now() > end {
            let _ = child.kill();
            let _ = child.wait();
            return Err(failed());
        }
        std::thread::sleep(Duration::from_millis(100));
    }
    features(&reader.join().map_err(|_| failed())?).ok_or_else(failed)
}

/// Only the per-feature lines of schema 1 go to the page.
fn features(text: &str) -> Option<Value> {
    let v: Value = serde_json::from_str(text).ok().filter(|v: &Value| v["schema"] == json!(1))?;
    let rows: Vec<Value> = v["features"]
        .as_array()?
        .iter()
        .map(|f| json!({"id": f["id"].as_str(), "title": f["title"].as_str(), "status": f["status"].as_str(), "action": f["action"].as_str()}))
        .collect();
    Some(json!({ "features": rows }))
}

#[tauri::command]
pub async fn readiness() -> Result<Value, String> {
    crate::work(|| models_list(&docket(), Duration::from_secs(60))).await
}

#[cfg(test)]
mod tests {
    use super::*;

    fn state(extra: &str) -> String {
        format!(r#"{{"version":1,"state":"standby","mode":"wake","continuous_remaining_s":null,"pid":7,"updated_ms":10000{extra}}}"#)
    }

    #[test]
    fn only_a_fresh_state_from_a_live_program_counts_as_running() {
        let running = read_state(&state(""), 11_000, |_| true);
        assert_eq!(running, json!({"running": true, "state": "standby", "mode": "wake", "continuous_remaining_s": null}));
        let stopped = json!({"running": false});
        assert_eq!(read_state(&state(""), 10_000 + STALE_MS + 1, |_| true), stopped, "stale");
        assert_eq!(read_state(&state(""), 11_000, |_| false), stopped, "gone");
        for bad in [state("").replace("\"version\":1", "\"version\":2"), state("").replace("standby", "approving"), "{".into(), String::new()] {
            assert_eq!(read_state(&bad, 11_000, |_| true), stopped, "{bad}");
        }
    }

    #[test]
    fn a_voice_command_is_appended_and_the_control_file_is_never_created() {
        let dir = std::env::temp_dir().join(format!("kivon-voice-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let control = dir.join("voice-control");
        assert!(append(&control, "x").is_err() && !control.exists());
        std::fs::write(&control, "mode ptt\n").unwrap();
        append(&control, "mode wake").unwrap();
        assert_eq!(std::fs::read_to_string(&control).unwrap(), "mode ptt\nmode wake\n");
        let link = dir.join("link");
        std::os::unix::fs::symlink(&control, &link).unwrap();
        assert!(append(&link, "x").is_err(), "a link is not followed");
        assert!(voice_command("mode wake\nq".into()).is_err());
        assert!(voice_command("q".into()).is_err());
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn chosen_files_are_absolute_and_bounded() {
        assert_eq!(chosen(vec!["/a/b.pdf".into()]).unwrap(), ["/a/b.pdf"]);
        assert!(chosen(vec!["b.pdf".into()]).is_err());
        assert!(chosen(vec!["/a".into(); 201]).is_err());
    }

    #[test]
    fn model_readiness_takes_only_the_feature_lines_of_the_documented_shape() {
        let text = r#"{"schema":1,"roots":{"prefix":"/secret"},"features":[{"id":"voice","title":"Voice","ready":false,"status":"needs_install","missing":["x"],"action":"docket models install --profile voice"}],"components":[]}"#;
        assert_eq!(features(text).unwrap(), json!({"features": [{"id": "voice", "title": "Voice", "status": "needs_install", "action": "docket models install --profile voice"}]}));
        assert!(features(r#"{"schema":2,"features":[]}"#).is_none());
        assert!(features("no").is_none());
        assert!(models_list(Path::new("/nonexistent/docket"), Duration::from_secs(1)).is_err());
        assert!(models_list(Path::new("/bin/true"), Duration::from_secs(5)).is_err());
    }
}
