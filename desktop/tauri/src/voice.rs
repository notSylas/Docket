//! The voice program as this window runs and tests it. The page chooses only from closed lists: which of two tests, and
//! device identifiers the runtime itself listed. The program and its arguments are fixed here. Starting it is always a
//! person's click, always in push-to-talk, so nothing is listened to until the microphone button is pressed.
use crate::local;
use serde_json::{json, Value};
use std::collections::VecDeque;
use std::io::{BufRead, BufReader, Read, Write};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, Command, Stdio};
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

#[tauri::command]
pub fn voice_devices_save(mic: Option<String>, speaker: Option<String>) -> Result<(), String> {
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
        out["saved"] = json!({"mic": mic, "speaker": speaker});
        Ok(out)
    })
    .await
}

// ----------------------------------------------------------------------------------------------------------- the program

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
                *STOPPED.lock().unwrap() = (!ok).then(|| format!("The voice program stopped. {why}"));
                drop(said);
                *talk = None;
            }
        }
    }
    json!({"started_here": false, "problem": STOPPED.lock().unwrap().clone()})
}

fn start(socket: &Path) -> Result<(), String> {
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
    c.args(["talk", "--answerer", "kernel", "--hands-free", "--listen", "ptt", "--wake", "on", "--partials", "on", "--tts", "supertonic", "--voice", "F1", "--assistant", "Kivon"])
        .arg("--socket").arg(socket).arg("--state-file").arg(state).arg("--control").arg(control);
    if let Some(scope) = scope_file() {
        c.env("DOCKET_VOICE_SCOPE", scope);
    }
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
    *talk = Some(Talk { stdin: child.stdin.take(), child, said });
    Ok(())
}

#[tauri::command]
pub async fn voice_start(app: tauri::State<'_, crate::App>) -> Result<(), String> {
    let socket = app.socket.clone();
    crate::work(move || start(&socket)).await
}

/// Stops only a program this window started: closing its input asks it to quit; after a moment it is ended.
#[tauri::command]
pub async fn voice_stop() -> Result<(), String> {
    crate::work(|| {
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
    })
    .await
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
        let (mic, speaker) = saved();
        let mut c = command(&r);
        c.args(["probe", kind]);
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
}
