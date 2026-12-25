//! The voice program as this window runs and tests it. The page chooses only from closed lists: which of two tests, and
//! device identifiers the runtime itself listed, and settings from closed lists and bounded numbers. The program and its
//! arguments are fixed here. It is started by a person's click or shortcut, in push-to-talk, so nothing is listened to
//! until they ask; only if they chose so in the settings does it start with the window or come back in wake-phrase mode.
use crate::{local, prefs};
use serde_json::{json, Value};
use std::collections::VecDeque;
use std::io::{BufRead, BufReader, Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

/// The program this window started, if any, and the last lines it wrote about itself.
struct Talk {
    child: Child,
    stdin: Option<ChildStdin>,
    said: Arc<Mutex<VecDeque<String>>>,
}

static TALK: Mutex<Option<Talk>> = Mutex::new(None);
/// Why a program this window started stopped, until it is started again.
static STOPPED: Mutex<Option<String>> = Mutex::new(None);
static TEST: Mutex<Option<Child>> = Mutex::new(None);
/// What was done differently from what was asked, for the page to say.
static NOTICE: Mutex<Option<String>> = Mutex::new(None);
/// A press of the shortcut that is waiting for the program to be ready.
static PRESSED: AtomicBool = AtomicBool::new(false);

struct Runtime {
    bin: PathBuf,
    root: PathBuf,
}

/// The installed runtime, else the one built in the source tree this window was built in.
fn runtime() -> Result<Runtime, String> {
    let set = |n: &str| std::env::var_os(n).filter(|v| !v.is_empty()).map(PathBuf::from);
    let exe = std::env::current_exe().ok();
    let tree = exe.as_deref().and_then(|e| e.ancestors().map(|a| a.join("voice")).find(|v| v.join("runtime/target/release/docket-voice-rd").is_file()));
    let bin = set("DOCKET_VOICE_BIN")
        .or_else(|| set("DOCKET_PREFIX").map(|p| p.join("bin/docket-voice-rd")).filter(|p| p.is_file()))
        .or_else(|| tree.as_ref().map(|v| v.join("runtime/target/release/docket-voice-rd")))
        .filter(|p| p.is_file())
        .ok_or("The voice runtime is not installed or not built (voice/runtime: cargo build --release).")?;
    let root = set("VOICE_RD_ROOT").or_else(|| set("DOCKET_PREFIX").map(|p| p.join("voice")).filter(|p| p.is_dir())).or(tree).ok_or("The voice models folder was not found.")?;
    Ok(Runtime { bin, root })
}

fn command(r: &Runtime) -> Command {
    let mut c = Command::new(&r.bin);
    c.env("VOICE_RD_ROOT", &r.root).current_dir(&r.root);
    c
}

// ------------------------------------------------------------------------------------------------------------- devices

fn settings_file() -> Option<PathBuf> {
    let set = |n: &str| std::env::var_os(n).filter(|v| !v.is_empty()).map(PathBuf::from);
    set("XDG_CONFIG_HOME").or_else(|| set("HOME").map(|h| h.join(".config"))).map(|d| d.join("docket/voice-devices.json"))
}

fn device_id(id: &str) -> bool {
    !id.is_empty() && id.len() <= 256 && !id.starts_with('-') && id.chars().all(|c| c.is_ascii_alphanumeric() || "._-:+".contains(c))
}

/// The saved choice; absent or unreadable means "the system's default".
fn saved() -> (Option<String>, Option<String>) {
    let v: Value = settings_file().and_then(|p| std::fs::read_to_string(p).ok()).and_then(|t| serde_json::from_str(&t).ok()).unwrap_or(Value::Null);
    let take = |k: &str| v[k].as_str().filter(|s| device_id(s)).map(String::from);
    (take("mic"), take("speaker"))
}

/// Where the documents ticked in the window are left for the voice program.
fn scope_file() -> Option<std::path::PathBuf> {
    local::voice_file("DOCKET_VOICE_CONTROL", "voice-control").map(|p| p.with_extension("scope"))
}

/// Spoken questions are limited to the same documents as typed ones. Identifiers only; the service still checks each.
#[tauri::command]
pub fn voice_scope(documents: Vec<String>) -> Result<(), String> {
    if documents.len() > 50 || documents.iter().any(|d| d.is_empty() || d.len() > 200 || !d.chars().all(|c| c.is_ascii_alphanumeric() || "-_.:".contains(c))) {
        return Err("That is not a list of documents.".into());
    }
    let file = scope_file().ok_or("There is no place for the voice settings.")?;
    let failed = |e: std::io::Error| format!("The voice program could not be told which documents to use: {e}");
    if let Some(dir) = file.parent() {
        std::fs::create_dir_all(dir).map_err(failed)?;
    }
    std::fs::write(file, serde_json::json!(documents).to_string()).map_err(failed)
}

/// A running program takes a new choice only when started again, so it is, in the mode it was in.
#[tauri::command]
pub async fn voice_devices_save(app: tauri::State<'_, crate::App>, mic: Option<String>, speaker: Option<String>) -> Result<(), String> {
    let socket = app.socket.clone();
    crate::work(move || {
        save_devices(mic, speaker)?;
        restart(&socket)
    })
    .await
}

fn save_devices(mic: Option<String>, speaker: Option<String>) -> Result<(), String> {
    if [&mic, &speaker].into_iter().flatten().any(|d| !device_id(d)) {
        return Err("That is not an audio device.".into());
    }
    let file = settings_file().ok_or("There is no configuration folder to keep the choice in.")?;
    let failed = |e: std::io::Error| format!("The choice could not be saved: {e}");
    if let Some(dir) = file.parent() {
        std::fs::create_dir_all(dir).map_err(failed)?;
    }
    std::fs::write(file, json!({"mic": mic, "speaker": speaker}).to_string()).map_err(failed)
}

fn probe_status(r: &Runtime) -> Result<Value, String> {
    let failed = |why: &str| format!("The audio devices could not be listed: {why}");
    let mut child = command(r).args(["probe", "status"]).stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::null()).spawn().map_err(|e| failed(&e.to_string()))?;
    let pipe = child.stdout.take().ok_or_else(|| failed("no output"))?;
    let reader = std::thread::spawn(move || {
        let mut text = String::new();
        let _ = pipe.take(1 << 20).read_to_string(&mut text);
        text
    });
    let end = Instant::now() + Duration::from_secs(10);
    while child.try_wait().map_err(|e| failed(&e.to_string()))?.is_none() {
        if Instant::now() > end {
            let _ = child.kill();
            let _ = child.wait();
            return Err(failed("the sound server did not answer"));
        }
        std::thread::sleep(Duration::from_millis(30));
    }
    reader.join().ok().and_then(|t| serde_json::from_str(t.lines().next()?).ok()).ok_or_else(|| failed("the runtime answered nothing"))
}

/// The saved identifier, if it still names exactly one device, which is what the runtime insists on.
fn present(wanted: &str, devices: &Value) -> bool {
    let wanted = wanted.to_lowercase();
    let names = |d: &&Value| ["id", "name"].iter().any(|k| d[*k].as_str().is_some_and(|v| v.to_lowercase().contains(&wanted)));
    devices.as_array().is_some_and(|all| all.iter().filter(names).count() == 1)
}

/// Which saved devices are not there. Nothing is called missing when the sound server could not be asked.
fn missing(status: &Value, mic: Option<&str>, speaker: Option<&str>) -> (bool, bool) {
    if status["audio_server"] != json!(true) {
        return (false, false);
    }
    (mic.is_some_and(|m| !present(m, &status["microphones"])), speaker.is_some_and(|s| !present(s, &status["speakers"])))
}

fn fallback_notice(mic: bool, speaker: bool) -> Option<String> {
    let what = match (mic, speaker) {
        (true, true) => "microphone and loudspeaker you chose are",
        (true, false) => "microphone you chose is",
        (false, true) => "loudspeaker you chose is",
        (false, false) => return None,
    };
    Some(format!("The {what} not connected, so the computer's default is being used."))
}

/// The devices to ask the runtime for: the saved ones, leaving out any that are unplugged so that voice still starts.
fn usable(r: &Runtime) -> (Option<String>, Option<String>) {
    let (mut mic, mut speaker) = saved();
    let mut gone = (false, false);
    if mic.is_some() || speaker.is_some() {
        if let Ok(status) = probe_status(r) {
            gone = missing(&status, mic.as_deref(), speaker.as_deref());
        }
    }
    if gone.0 {
        mic = None;
    }
    if gone.1 {
        speaker = None;
    }
    *NOTICE.lock().unwrap() = fallback_notice(gone.0, gone.1);
    (mic, speaker)
}

pub fn notice() -> Option<String> {
    NOTICE.lock().unwrap().clone()
}

#[tauri::command]
pub async fn voice_diagnose() -> Result<Value, String> {
    crate::work(|| {
        let (mic, speaker) = saved();
        let mut out = match runtime().and_then(|r| probe_status(&r)) {
            Ok(mut v) => {
                v["installed"] = json!(true);
                v
            }
            Err(e) => json!({"installed": false, "problem": e, "audio_server": false, "microphones": [], "speakers": [], "components": []}),
        };
        let gone = missing(&out, mic.as_deref(), speaker.as_deref());
        out["missing"] = json!({"mic": gone.0, "speaker": gone.1});
        out["saved"] = json!({"mic": mic, "speaker": speaker});
        Ok(out)
    })
    .await
}

// ----------------------------------------------------------------------------------------------------------- the program

/// A sentence a person can act on, from the last thing the program said.
fn friendly(said: &str) -> String {
    let low = said.to_lowercase();
    let has = |words: &[&str]| words.iter().any(|w| low.contains(w));
    let why = if has(&["matches 0 of the", "no input device", "microphone", "pactl", "pulse", "pipewire", "alsa"]) {
        "The microphone or loudspeaker could not be opened. Check that it is plugged in, or choose another in Settings."
    } else if has(&["no such file", "not found", "missing"]) {
        "A part of the voice program is not installed."
    } else if has(&["out of memory", "cuda", "cannot allocate"]) {
        "There was not enough memory to load the speech models."
    } else if has(&["timed out", "timeout", "did not become ready"]) {
        "The speech models took too long to load. Try again."
    } else if has(&["docketd", "socket", "connection refused"]) {
        "The voice program could not reach the assistant."
    } else {
        "Something went wrong inside the voice program."
    };
    // The program's own words stay at the end, for whoever has to look into it.
    let detail: String = said.trim().chars().take(200).collect();
    if detail.is_empty() { why.to_string() } else { format!("{why} (Details: {detail})") }
}

/// What is known about a program that has not (or no longer) published a state.
pub fn lifecycle() -> Value {
    let mut talk = TALK.lock().unwrap();
    if let Some(t) = talk.as_mut() {
        match t.child.try_wait() {
            Ok(None) => return json!({"started_here": true}),
            status => {
                std::thread::sleep(Duration::from_millis(50)); // let the last lines arrive
                let said = t.said.lock().unwrap();
                let why = said.iter().rev().find(|l| l.starts_with("Error") || l.contains("failed") || l.contains("stopped"))
                    .or_else(|| said.back()).cloned().unwrap_or_default();
                let ok = matches!(status, Ok(Some(s)) if s.success());
                *STOPPED.lock().unwrap() = (!ok).then(|| format!("The voice program stopped. {}", friendly(&why)));
                drop(said);
                *talk = None;
            }
        }
    }
    json!({"started_here": false, "problem": STOPPED.lock().unwrap().clone()})
}

/// The settings as the runtime's arguments. `mode` is what to listen in from the start.
fn options(settings: &Value, mode: &str) -> Vec<String> {
    let text = |v: &Value, usual: &str| v.as_str().unwrap_or(usual).to_string();
    let number = |k: &str, usual: f64| settings[k].as_f64().unwrap_or(usual).to_string();
    let mut out: Vec<String> = ["--listen", mode, "--voice", &text(&settings["voice"], "F1"), "--rate", &number("speed", 1.0), "--gain", &number("volume", 0.8)]
        .map(String::from)
        .to_vec();
    if settings["interrupt_by_voice"] == json!(true) {
        out.extend(["--voice-stop", "on"].map(String::from));
    }
    out
}

/// Push-to-talk, unless the person asked for the wake phrase to be remembered and was last using it. Continuous mode
/// ends by itself and is never brought back.
fn first_mode(settings: &Value, last: &Value) -> &'static str {
    if settings["remember_mode"] == json!(true) && last.as_str() == Some("wake") { "wake" } else { "ptt" }
}

fn start(socket: &Path) -> Result<(), String> {
    let mode = first_mode(&prefs::settings(), &prefs::noted("mode"));
    start_in(socket, mode)
}

fn start_in(socket: &Path, mode: &str) -> Result<(), String> {
    if local::current_state()["running"] == json!(true) {
        return Err("Voice is already running.".into());
    }
    lifecycle();
    let mut talk = TALK.lock().unwrap();
    if talk.is_some() {
        return Err("Voice is already starting.".into());
    }
    let r = runtime()?;
    let (mic, speaker) = usable(&r);
    let state = local::voice_file("DOCKET_VOICE_STATE", "voice-state.json").ok_or("There is no place for the voice state.")?;
    let control = local::voice_file("DOCKET_VOICE_CONTROL", "voice-control").ok_or("There is no place for the voice controls.")?;
    let failed = |e: std::io::Error| format!("The voice program could not be started: {e}");
    if let Some(dir) = control.parent() {
        use std::os::unix::fs::DirBuilderExt;
        std::fs::DirBuilder::new().recursive(true).mode(0o700).create(dir).map_err(failed)?;
    }
    let _ = std::fs::remove_file(&control);
    std::fs::File::create_new(&control).map_err(failed)?;
    let mut c = command(&r);
    c.args(["talk", "--answerer", "kernel", "--hands-free", "--wake", "on", "--partials", "on", "--tts", "supertonic", "--assistant", "Kivon"])
        .args(options(&prefs::settings(), mode))
        .arg("--socket").arg(socket).arg("--state-file").arg(state).arg("--control").arg(control);
    if let Some(scope) = scope_file() {
        c.env("DOCKET_VOICE_SCOPE", scope);
    }
    if let Some(m) = mic {
        c.args(["--mic", &m]);
    }
    if let Some(s) = speaker {
        c.args(["--speaker", &s]);
    }
    // Its transcripts go nowhere; only its complaints are kept, in memory.
    let mut child = c.stdin(Stdio::piped()).stdout(Stdio::null()).stderr(Stdio::piped()).spawn().map_err(failed)?;
    let said = Arc::new(Mutex::new(VecDeque::new()));
    if let Some(err) = child.stderr.take() {
        let said = said.clone();
        std::thread::spawn(move || {
            for line in BufReader::new(err).split(b'\n').map_while(Result::ok) {
                let mut said = said.lock().unwrap();
                said.push_back(String::from_utf8_lossy(&line).chars().take(300).collect::<String>());
                if said.len() > 12 {
                    said.pop_front();
                }
            }
        });
    }
    *STOPPED.lock().unwrap() = None;
    *talk = Some(Talk { stdin: child.stdin.take(), child, said });
    Ok(())
}

#[tauri::command]
pub async fn voice_start(app: tauri::State<'_, crate::App>) -> Result<(), String> {
    let socket = app.socket.clone();
    crate::work(move || start(&socket)).await
}

/// Stops only a program this window started: closing its input asks it to quit; after a moment it is ended.
fn stop() -> Result<(), String> {
    PRESSED.store(false, Ordering::SeqCst);
    let Some(mut t) = TALK.lock().unwrap().take() else { return Err("This window did not start the voice program.".into()) };
    if let Some(mut input) = t.stdin.take() {
        let _ = input.write_all(b"q\n");
    }
    let end = Instant::now() + Duration::from_secs(4);
    while matches!(t.child.try_wait(), Ok(None)) && Instant::now() < end {
        std::thread::sleep(Duration::from_millis(50));
    }
    let _ = t.child.kill();
    let _ = t.child.wait();
    *STOPPED.lock().unwrap() = None;
    Ok(())
}

#[tauri::command]
pub async fn voice_stop() -> Result<(), String> {
    crate::work(stop).await
}

pub fn started_here() -> bool {
    lifecycle()["started_here"] == json!(true)
}

/// Start a program this window is running again, so that changed settings take hold. Otherwise nothing happens.
pub fn restart(socket: &Path) -> Result<(), String> {
    if !started_here() {
        return Ok(());
    }
    let mode = if local::current_state()["mode"] == json!("wake") { "wake" } else { "ptt" };
    stop()?;
    start_in(socket, mode)
}

/// Start voice with the window, if the person chose that.
pub fn start_with_window(socket: std::path::PathBuf) {
    if prefs::settings()["start_voice"] == json!(true) {
        std::thread::spawn(move || {
            if let Err(e) = start(&socket) {
                *STOPPED.lock().unwrap() = Some(e);
            }
        });
    }
}

/// What a press means, given what the running program says it is doing.
fn press(state: &Value) -> &'static [&'static str] {
    match (state["state"].as_str(), state["mode"].as_str()) {
        (Some("activated"), _) => &["ptt end"],
        (_, Some("off")) => &["mode ptt", "ptt start"],
        _ => &["ptt start"],
    }
}

/// The shortcut or the tray's "Talk": talk, or send what was said. Starts the program first if it is not running.
pub fn talk(socket: std::path::PathBuf) {
    std::thread::spawn(move || {
        let state = local::current_state();
        if state["running"] == json!(true) {
            for command in press(&state) {
                let _ = local::voice_command((*command).to_string());
            }
            return;
        }
        if PRESSED.swap(true, Ordering::SeqCst) {
            return; // already waiting for it to be ready
        }
        if !started_here() {
            if let Err(e) = start(&socket) {
                PRESSED.store(false, Ordering::SeqCst);
                *STOPPED.lock().unwrap() = Some(e.clone());
                let _ = local::notify(e);
                return;
            }
        }
        let end = Instant::now() + Duration::from_secs(120);
        while PRESSED.load(Ordering::SeqCst) && Instant::now() < end {
            let state = local::current_state();
            if state["running"] == json!(true) {
                for command in press(&state) {
                    let _ = local::voice_command((*command).to_string());
                }
                break;
            }
            if !started_here() {
                break;
            }
            std::thread::sleep(Duration::from_millis(250));
        }
        PRESSED.store(false, Ordering::SeqCst);
    });
}

// --------------------------------------------------------------------------------------------------------------- tests

#[tauri::command]
pub async fn voice_test(kind: String, on_event: tauri::ipc::Channel<Value>) -> Result<(), String> {
    let kind = match kind.as_str() {
        "mic" => "mic",
        "speaker" => "speaker",
        _ => return Err("That is not a voice test.".into()),
    };
    crate::work(move || {
        let r = runtime()?;
        let (mic, speaker) = usable(&r);
        let mut c = command(&r);
        c.args(["probe", kind]).args(["--gain", &prefs::settings()["volume"].as_f64().unwrap_or(0.8).max(0.1).to_string()]);
        if let Some(m) = mic.filter(|_| kind == "mic") {
            c.args(["--mic", &m]);
        }
        if let Some(s) = speaker {
            c.args(["--speaker", &s]);
        }
        let pipe = {
            let mut test = TEST.lock().unwrap();
            if test.as_mut().is_some_and(|t| matches!(t.try_wait(), Ok(None))) {
                return Err("A test is already running.".into());
            }
            // Its input stays open with the child kept here, so it ends if this window does.
            let mut child = c.stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null()).spawn().map_err(|e| format!("The test could not be started: {e}"))?;
            let pipe = child.stdout.take().ok_or("The test gave no output.")?;
            *test = Some(child);
            pipe
        };
        let mut finished = false;
        for line in BufReader::new(pipe).lines().map_while(Result::ok) {
            if let Ok(event) = serde_json::from_str::<Value>(&line) {
                finished |= event["event"] == "done";
                let _ = on_event.send(event);
            }
        }
        let stopped = TEST.lock().unwrap().take().map(|mut t| {
            let _ = t.wait();
        });
        if !finished && stopped.is_some() {
            return Err("The test stopped unexpectedly.".into());
        }
        Ok(())
    })
    .await
}

/// Ends a running test, which closes the microphone and stops the sound.
#[tauri::command]
pub fn voice_test_stop() {
    if let Some(mut t) = TEST.lock().unwrap().take() {
        let _ = t.kill();
        let _ = t.wait();
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn only_a_plain_device_identifier_is_passed_on() {
        assert!(super::device_id("alsa_input.usb-Sonix_Technology_Co.__Ltd._Lenovo-02.iec958-stereo"));
        for bad in ["", "--verbose", "a b", "a;b", "$(x)", "a\n"] {
            assert!(!super::device_id(bad), "{bad:?}");
        }
    }

    #[test]
    fn an_unplugged_device_is_left_out_and_said_so() {
        use super::*;
        let status = json!({"audio_server": true, "microphones": [{"id": "alsa_input.usb-one", "name": "USB One"}], "speakers": []});
        assert_eq!(missing(&status, Some("alsa_input.usb-one"), None), (false, false));
        assert_eq!(missing(&status, Some("alsa_input.usb-two"), Some("alsa_output.x")), (true, true));
        assert_eq!(missing(&json!({"audio_server": false, "microphones": []}), Some("a"), None), (false, false));
        assert_eq!(fallback_notice(true, false).unwrap(), "The microphone you chose is not connected, so the computer's default is being used.");
        assert!(fallback_notice(false, false).is_none());
    }

    #[test]
    fn settings_become_arguments_and_only_a_chosen_wake_phrase_comes_back() {
        use super::*;
        let off = json!({"remember_mode": false, "voice": "M2", "speed": 1.2, "volume": 0.0, "interrupt_by_voice": false});
        assert_eq!(first_mode(&off, &json!("wake")), "ptt");
        let on = json!({"remember_mode": true, "interrupt_by_voice": true});
        assert_eq!(first_mode(&on, &json!("wake")), "wake");
        assert_eq!(first_mode(&on, &json!("continuous")), "ptt");
        assert_eq!(options(&off, "ptt"), ["--listen", "ptt", "--voice", "M2", "--rate", "1.2", "--gain", "0"]);
        assert!(options(&on, "wake").ends_with(&["--voice-stop".into(), "on".into()]));
    }

    #[test]
    fn a_press_starts_or_sends() {
        use super::*;
        assert_eq!(press(&json!({"state": "activated", "mode": "ptt"})), ["ptt end"]);
        assert_eq!(press(&json!({"state": "disabled", "mode": "off"})), ["mode ptt", "ptt start"]);
        assert_eq!(press(&json!({"state": "standby", "mode": "ptt"})), ["ptt start"]);
    }

    #[test]
    fn a_failure_is_put_plainly() {
        use super::*;
        assert!(friendly("Error: \"alsa_input.x\" matches 0 of the sources: A | B").starts_with("The microphone or loudspeaker"));
        assert!(friendly("Error: boom").contains("Details: Error: boom"));
        assert!(!friendly("").contains("Details"));
    }
}
