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
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

/// The program this window started, if any, and the last lines it wrote about itself.
struct Talk {
    child: Child,
    stdin: Option<ChildStdin>,
    /// What it was started in, for a restart before it has said anything about itself.
    began: (&'static str, bool),
    said: Arc<Mutex<VecDeque<String>>>,
}

static TALK: Mutex<Option<Talk>> = Mutex::new(None);
/// Why a program this window started stopped, until it is started again.
static STOPPED: Mutex<Option<String>> = Mutex::new(None);
static TEST: Mutex<Option<(u64, Child)>> = Mutex::new(None);
/// Each test has its own number, so the end of an old one never takes away a newer one.
static TESTS: AtomicU64 = AtomicU64::new(0);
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
        .ok_or("The voice program is not built. In the Docket folder run voice/build.sh (or start again with ./docket start --ui web), then check again.")?;
    let root = set("VOICE_RD_ROOT").or_else(|| set("DOCKET_PREFIX").map(|p| p.join("voice")).filter(|p| p.is_dir())).or(tree).ok_or("The voice folder with the speech models was not found. Set VOICE_RD_ROOT to it and start Kivon again.")?;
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
    write_scope(&file, &documents).map_err(failed)
}

/// Replaced whole: the program reading it must never see half a list.
fn write_scope(file: &Path, documents: &[String]) -> std::io::Result<()> {
    let part = file.with_extension("scope.part");
    std::fs::write(&part, serde_json::json!(documents).to_string())?;
    std::fs::rename(part, file)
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

/// For a test: the saved devices, leaving out any that are unplugged, and whether one was left out. The talking program
/// does this for itself and says so; the test program insists on the devices it is given.
fn usable(r: &Runtime) -> (Option<String>, Option<String>, bool) {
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
    (mic, speaker, gone.0 || gone.1)
}

/// The "Voice conversation" line of the installed-features list, from what this window would actually start. The other
/// lines are left as they are.
pub fn in_readiness(mut list: Value) -> Value {
    let found = runtime().and_then(|r| probe_status(&r));
    if let Some(row) = list["features"].as_array_mut().and_then(|rows| rows.iter_mut().find(|r| r["id"] == "voice")) {
        let (status, action) = voice_row(&found);
        row["status"] = json!(status);
        row["action"] = action.map_or(Value::Null, Value::String);
    }
    list
}

fn voice_row(found: &Result<Value, String>) -> (&'static str, Option<String>) {
    let status = match found {
        Ok(v) => v,
        Err(e) => return ("needs_install", Some(e.clone())),
    };
    let missing: Vec<String> = status["components"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|c| c["ok"] != json!(true))
        .map(|c| format!("{}: {}", c["title"].as_str().unwrap_or("A part"), c["detail"].as_str().unwrap_or("missing")))
        .collect();
    if status["components"].as_array().is_none_or(Vec::is_empty) {
        ("unknown", None)
    } else if missing.is_empty() {
        ("ready", None)
    } else {
        ("needs_install", Some(missing.join("; ")))
    }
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
    // The runtime's own sentences already say what to do.
    if ["already running", "restart kivon", "settings, voice"].iter().any(|w| low.contains(w)) {
        return said.trim().trim_start_matches("Error: ").chars().take(300).collect();
    }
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
    let speak = if settings["speak_replies"] == json!(false) { "off" } else { "on" };
    ["--listen", mode, "--speak", speak, "--voice", &text(&settings["voice"], "F1"), "--rate", &number("speed", 1.0), "--gain", &number("volume", 0.8)]
        .map(String::from)
        .to_vec()
}

/// Push-to-talk, unless the person asked for the wake phrase to be remembered and was last using it. Continuous mode
/// ends by itself and is never brought back.
fn first_mode(settings: &Value, last: &Value) -> &'static str {
    if settings["remember_mode"] == json!(true) && last.as_str() == Some("wake") { "wake" } else { "ptt" }
}

fn start(socket: &Path) -> Result<(), String> {
    let mode = first_mode(&prefs::settings(), &prefs::noted("mode"));
    start_in(socket, mode, false)
}

fn start_in(socket: &Path, mode: &'static str, muted: bool) -> Result<(), String> {
    if local::current_state()["running"] == json!(true) {
        return Err("Voice is already running.".into());
    }
    lifecycle();
    let mut talk = TALK.lock().unwrap();
    if talk.is_some() {
        return Err("Voice is already starting.".into());
    }
    let r = runtime()?;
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
    let settings = prefs::settings();
    c.args(["talk", "--answerer", "kernel", "--hands-free", "--wake", "on", "--partials", "on", "--tts", "supertonic", "--assistant", "Kivon"])
        .args(options(&settings, mode))
        .args(["--muted", if muted { "on" } else { "off" }])
        .arg("--socket").arg(socket).arg("--state-file").arg(state).arg("--control").arg(control);
    if let Some(scope) = scope_file() {
        // The program refuses to ask anything when this cannot be read, so "nothing ticked" is written out.
        if !scope.exists() {
            write_scope(&scope, &[]).map_err(failed)?;
        }
        c.env("DOCKET_VOICE_SCOPE", scope);
    }
    // What was said is written to disk only if the person turned the diagnostic log on.
    if settings["diagnostic_log"] == json!(true) {
        if let Some(log) = local::voice_file("DOCKET_VOICE_LOG", "voice.jsonl") {
            use std::os::unix::fs::OpenOptionsExt;
            std::fs::OpenOptions::new().create(true).append(true).mode(0o600).open(&log).map_err(failed)?;
            c.arg("--log").arg(log);
        }
    }
    // A saved device that is unplugged is the runtime's to handle: it uses the default and says so.
    let (mic, speaker) = saved();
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
    *talk = Some(Talk { stdin: child.stdin.take(), child, began: (mode, muted), said });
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

/// Off, as far as anything published can tell.
fn silent(state: &Value) -> bool {
    state["running"] != json!(true) || state["mode"] == json!("off")
}

/// Ask a running program to stop listening and wait until it says it has.
fn turn_off(state: impl Fn() -> Value, mut send: impl FnMut(&str) -> Result<(), String>, wait: Duration) -> Result<(), String> {
    if silent(&state()) {
        return Ok(());
    }
    send("mode off")?;
    let end = Instant::now() + wait;
    while !silent(&state()) {
        if Instant::now() >= end {
            return Err("Voice did not confirm that it stopped listening.".into());
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    Ok(())
}

/// The microphone off, whoever started the program. Ok only when that is known to be so.
pub fn quiet() -> Result<(), String> {
    let _ = stop();
    turn_off(local::current_state, |c| local::voice_command(c.to_string()), Duration::from_secs(3))
}

/// What to put back after a test that needed the microphone and speaker to itself.
fn mode_after_test(state: &Value) -> Option<&'static str> {
    if state["running"] != json!(true) {
        return None;
    }
    match state["mode"].as_str() {
        Some("wake") => Some("mode wake"),
        Some("ptt" | "continuous") => Some("mode ptt"),
        _ => None,
    }
}

/// Listening suspended for as long as this is held, so that a test is never heard as a request.
struct Suspended(Option<&'static str>);

impl Suspended {
    fn now() -> Result<Suspended, String> {
        let state = local::current_state();
        if state["running"] != json!(true) && started_here() {
            return Err("Voice is still starting. Try the test again in a moment.".into());
        }
        let back = mode_after_test(&state);
        let held = Suspended(back);
        turn_off(local::current_state, |c| local::voice_command(c.to_string()), Duration::from_secs(3))?;
        Ok(held)
    }
}

impl Drop for Suspended {
    fn drop(&mut self) {
        if let Some(mode) = self.0 {
            std::thread::sleep(Duration::from_millis(300)); // the last of the test's sound dies away
            let _ = local::voice_command(mode.to_string());
        }
    }
}

pub fn started_here() -> bool {
    lifecycle()["started_here"] == json!(true)
}

/// Start a program this window is running again, so that changed settings take hold. Otherwise nothing happens.
pub fn restart(socket: &Path) -> Result<(), String> {
    if !started_here() {
        return Ok(());
    }
    let began = TALK.lock().unwrap().as_ref().map_or(("ptt", false), |t| t.began);
    let (mode, muted) = resume(&local::current_state(), began);
    stop()?;
    start_in(socket, mode, muted)
}

/// The mode and the mute to start again in, carried separately: a restart never turns listening on. A continuous
/// session is not brought back.
fn resume(state: &Value, began: (&'static str, bool)) -> (&'static str, bool) {
    if state["running"] != json!(true) {
        return began;
    }
    let mode = match state["mode"].as_str() {
        Some("wake") => "wake",
        Some("off") => "off",
        _ => "ptt",
    };
    (mode, state["muted"] == json!(true) || (state["state"] == json!("disabled") && mode != "off"))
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
    // Only a request opened by talking is sent by pressing again: "activated" also follows the wake phrase.
    // A runtime that does not say is judged as before.
    let talking = state["ptt"].as_bool().unwrap_or(state["state"] == json!("activated"));
    if talking {
        return &["ptt end"];
    }
    match (state["state"].as_str(), state["mode"].as_str()) {
        (_, Some("off")) => &["mode ptt", "ptt start"],
        (Some("disabled"), _) => &["m", "ptt start"], // muted: a press means talk, so unmute first
        _ => &["ptt start"],
    }
}

/// A press opens the microphone only if voice is ready this soon after it; later, the person may be doing something else.
const PRESS_FRESH: Duration = Duration::from_secs(10);

fn press_still_wanted(since_press: Duration) -> bool {
    since_press <= PRESS_FRESH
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
        let pressed_at = Instant::now();
        let end = pressed_at + Duration::from_secs(120);
        while PRESSED.load(Ordering::SeqCst) && Instant::now() < end {
            let state = local::current_state();
            if state["running"] == json!(true) {
                if press_still_wanted(pressed_at.elapsed()) {
                    for command in press(&state) {
                        let _ = local::voice_command((*command).to_string());
                    }
                } else {
                    let _ = local::notify("Voice is ready. Press the shortcut again to talk.".into());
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
        let (mic, speaker, unplugged) = usable(&r);
        if unplugged {
            let _ = on_event.send(json!({"event": "notice", "message": "A device you chose is not connected, so this test uses the computer's default."}));
        }
        let settings = prefs::settings();
        let mut c = command(&r);
        c.args(["probe", kind]).args(["--gain", &settings["volume"].as_f64().unwrap_or(0.8).max(0.1).to_string()]);
        if kind == "speaker" {
            c.args(speaker_voice(&settings));
        }
        if let Some(m) = mic.filter(|_| kind == "mic") {
            c.args(["--mic", &m]);
        }
        if let Some(s) = speaker {
            c.args(["--speaker", &s]);
        }
        let _listening = Suspended::now()?;
        let id = TESTS.fetch_add(1, Ordering::SeqCst);
        let pipe = {
            let mut test = TEST.lock().unwrap();
            if test.as_mut().is_some_and(|(_, t)| matches!(t.try_wait(), Ok(None))) {
                return Err("A test is already running.".into());
            }
            // Its input stays open with the child kept here, so it ends if this window does.
            let mut child = c.stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null()).spawn().map_err(|e| format!("The test could not be started: {e}"))?;
            let pipe = child.stdout.take().ok_or("The test gave no output.")?;
            *test = Some((id, child));
            pipe
        };
        let mut finished = false;
        for line in BufReader::new(pipe).lines().map_while(Result::ok) {
            if let Ok(event) = serde_json::from_str::<Value>(&line) {
                finished |= event["event"] == "done";
                let _ = on_event.send(event);
            }
        }
        let stopped = mine(&mut TEST.lock().unwrap(), id).map(|mut t| {
            let _ = t.wait();
        });
        if !finished && stopped.is_some() {
            return Err("The test stopped unexpectedly.".into());
        }
        Ok(())
    })
    .await
}

/// The held test, only if it is the one numbered.
fn mine<T>(held: &mut Option<(u64, T)>, id: u64) -> Option<T> {
    if held.as_ref().is_some_and(|(n, _)| *n == id) { held.take().map(|(_, t)| t) } else { None }
}

/// The voice and speed the person chose, so the speaker test sounds like the replies will.
fn speaker_voice(settings: &Value) -> [String; 4] {
    ["--voice".into(), settings["voice"].as_str().unwrap_or("F1").into(), "--rate".into(), settings["speed"].as_f64().unwrap_or(1.0).to_string()]
}

/// Ends a running test, which closes the microphone and stops the sound.
#[tauri::command]
pub fn voice_test_stop() {
    if let Some((_, mut t)) = TEST.lock().unwrap().take() {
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
    fn an_unplugged_device_is_noticed() {
        use super::*;
        let status = json!({"audio_server": true, "microphones": [{"id": "alsa_input.usb-one", "name": "USB One"}], "speakers": []});
        assert_eq!(missing(&status, Some("alsa_input.usb-one"), None), (false, false));
        assert_eq!(missing(&status, Some("alsa_input.usb-two"), Some("alsa_output.x")), (true, true));
        assert_eq!(missing(&json!({"audio_server": false, "microphones": []}), Some("a"), None), (false, false));
    }

    #[test]
    fn settings_become_arguments_and_only_a_chosen_wake_phrase_comes_back() {
        use super::*;
        let off = json!({"remember_mode": false, "voice": "M2", "speed": 1.2, "volume": 0.0, "speak_replies": false});
        assert_eq!(first_mode(&off, &json!("wake")), "ptt");
        let on = json!({"remember_mode": true});
        assert_eq!(first_mode(&on, &json!("wake")), "wake");
        assert_eq!(first_mode(&on, &json!("continuous")), "ptt");
        assert_eq!(options(&off, "ptt"), ["--listen", "ptt", "--speak", "off", "--voice", "M2", "--rate", "1.2", "--gain", "0"]);
        assert_eq!(options(&on, "wake")[..4], ["--listen", "wake", "--speak", "on"]);
        // Interrupting by voice has not met its acceptance figures and is not offered.
        assert!(!options(&on, "wake").iter().any(|a| a == "--voice-stop" || a == "--barge-in"));
    }

    #[test]
    fn a_restart_keeps_the_mode_and_the_mute() {
        use super::*;
        let is = |state: &str, mode: &str| json!({"running": true, "state": state, "mode": mode});
        assert_eq!(resume(&is("disabled", "wake"), ("ptt", false)), ("wake", true));
        assert_eq!(resume(&is("standby", "wake"), ("ptt", false)), ("wake", false));
        assert_eq!(resume(&is("disabled", "off"), ("ptt", false)), ("off", false));
        assert_eq!(resume(&is("disabled", "continuous"), ("wake", false)), ("ptt", true));
        assert_eq!(resume(&json!({"running": true, "state": "disabled", "mode": "off", "muted": true}), ("ptt", false)), ("off", true));
        assert_eq!(resume(&json!({"running": false}), ("wake", true)), ("wake", true));
    }

    #[test]
    fn a_press_starts_or_sends() {
        use super::*;
        assert_eq!(press(&json!({"state": "activated", "mode": "ptt"})), ["ptt end"]);
        assert_eq!(press(&json!({"state": "disabled", "mode": "off"})), ["mode ptt", "ptt start"]);
        assert_eq!(press(&json!({"state": "standby", "mode": "ptt"})), ["ptt start"]);
    }

    #[test]
    fn a_wake_activation_is_not_a_held_request() {
        use super::*;
        assert_eq!(press(&json!({"state": "activated", "mode": "wake", "ptt": false})), ["ptt start"]);
        assert_eq!(press(&json!({"state": "activated", "mode": "wake", "ptt": true})), ["ptt end"]);
        assert!(press_still_wanted(Duration::from_secs(3)) && !press_still_wanted(Duration::from_secs(40)));
    }

    #[test]
    fn turning_off_is_confirmed_or_reported() {
        use super::*;
        let listening = json!({"running": true, "mode": "wake"});
        let asked = std::cell::Cell::new(false);
        let obeys = || if asked.get() { json!({"running": true, "mode": "off"}) } else { listening.clone() };
        assert!(turn_off(obeys, |c| { assert_eq!(c, "mode off"); asked.set(true); Ok(()) }, Duration::from_millis(200)).is_ok());
        assert!(turn_off(|| listening.clone(), |_| Ok(()), Duration::from_millis(100)).is_err(), "it never said it stopped");
        assert!(turn_off(|| listening.clone(), |_| Err("no".into()), Duration::from_millis(100)).is_err());
        assert!(turn_off(|| json!({"running": false}), |_| panic!("nothing to ask"), Duration::ZERO).is_ok());
    }

    #[test]
    fn a_test_is_kept_apart_from_listening_and_from_other_tests() {
        use super::*;
        assert_eq!(mode_after_test(&json!({"running": true, "mode": "wake"})), Some("mode wake"));
        assert_eq!(mode_after_test(&json!({"running": true, "mode": "continuous"})), Some("mode ptt"));
        assert_eq!(mode_after_test(&json!({"running": true, "mode": "off"})), None);
        let mut held = Some((2u64, "newer"));
        assert_eq!(mine(&mut held, 1), None);
        assert_eq!((mine(&mut held, 2), held), (Some("newer"), None));
        assert_eq!(speaker_voice(&json!({"voice": "M2", "speed": 1.2})), ["--voice", "M2", "--rate", "1.2"]);
    }

    #[test]
    fn the_installed_list_says_what_the_voice_program_says() {
        use super::*;
        let part = |ok: bool| json!({"title": "Speech detector", "ok": ok, "detail": "the model is missing"});
        assert_eq!(voice_row(&Ok(json!({"components": [part(true)]}))), ("ready", None));
        assert_eq!(voice_row(&Ok(json!({"components": [part(true), part(false)]}))), ("needs_install", Some("Speech detector: the model is missing".into())));
        assert_eq!(voice_row(&Err("not built".into())), ("needs_install", Some("not built".into())));
        assert_eq!(voice_row(&Ok(json!({}))).0, "unknown");
    }

    #[test]
    fn a_failure_is_put_plainly() {
        use super::*;
        assert!(friendly("Error: \"alsa_input.x\" matches 0 of the sources: A | B").starts_with("The microphone or loudspeaker"));
        assert!(friendly("Error: boom").contains("Details: Error: boom"));
        assert_eq!(friendly("Error: Voice is already running: another program is listening. Stop it first."), "Voice is already running: another program is listening. Stop it first.");
        assert!(!friendly("").contains("Details"));
    }
}
