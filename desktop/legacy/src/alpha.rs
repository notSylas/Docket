//! Private-alpha seams, all read-only and off unless the launcher sets them:
//! `DOCKET_ALPHA_BANNER` (a visible "experimental" label) and `DOCKET_VOICE_LOG` (the KIVON voice companion's own event log,
//! whose last real event says what the voice side is doing). Nothing here is simulated or timer-driven.
use std::path::PathBuf;
use std::sync::Mutex;
use std::time::{Duration, Instant, SystemTime};

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum VoiceTone {
    Idle,
    Active,
    Warn,
    Bad,
}

#[allow(clippy::type_complexity)]
pub struct Alpha {
    pub banner: Option<String>,
    /// The menu label of the voice used when the user has not chosen one.
    pub default_voice: &'static str,
    voice_log: Option<PathBuf>,
    voice_control: Option<PathBuf>,
    cache: Mutex<Option<(Instant, Option<(String, VoiceTone)>)>>,
    feed: Mutex<Feed>,
    /// The launcher (`alpha.sh`) and scratch library the voice companion is started from by the desktop.
    launch: Option<(PathBuf, PathBuf)>,
    /// The companion started from here. Only this process is ever stopped by the desktop.
    child: Mutex<Option<std::process::Child>>,
    pub prefs: Mutex<VoicePrefs>,
    /// What `pgrep -f` looks for to find a companion this app did not start.
    probe: &'static str,
}

/// What the desktop passes to the voice companion when it starts it.
#[derive(Clone, Debug, PartialEq)]
pub struct VoicePrefs {
    pub mic: String,
    /// Empty is the system default.
    pub speaker: String,
    /// "engine voice" as `alpha.sh voices` names them; empty keeps the saved choice.
    pub voice: String,
    pub proactivity: String,
    pub wake: bool,
    /// Speaking rate, 1.0 = the voice's normal pace. Only engines listed by `supports_rate` use it.
    pub rate: f32,
    /// Let speech interrupt the assistant (experimental: echo cancellation, untested on open speakers).
    pub barge_in: bool,
}

impl Default for VoicePrefs {
    fn default() -> Self {
        Self {
            mic: String::new(),
            speaker: String::new(),
            voice: String::new(),
            proactivity: "low".into(),
            wake: true,
            rate: 1.0,
            barge_in: false,
        }
    }
}

impl VoicePrefs {
    /// Only what the user chose in the Voice menu is kept, next to the scratch library it belongs to.
    pub fn to_json(&self) -> String {
        serde_json::json!({"mic": self.mic, "speaker": self.speaker, "voice": self.voice, "proactivity": self.proactivity, "wake": self.wake, "rate": self.rate, "barge_in": self.barge_in}).to_string()
    }

    /// A missing, damaged or unrecognised value falls back to the default for that field.
    pub fn from_json(text: &str) -> Self {
        let v: serde_json::Value = serde_json::from_str(text).unwrap_or_default();
        let d = Self::default();
        let word = |k: &str| v[k].as_str().unwrap_or("").to_string();
        Self {
            mic: word("mic"),
            speaker: word("speaker"),
            voice: Some(word("voice"))
                .filter(|x| VOICES.iter().any(|(l, _, _)| l == x))
                .unwrap_or(d.voice),
            proactivity: Some(word("proactivity"))
                .filter(|x| ["off", "low", "balanced", "high"].contains(&x.as_str()))
                .unwrap_or(d.proactivity),
            wake: v["wake"].as_bool().unwrap_or(d.wake),
            rate: v["rate"]
                .as_f64()
                .map(|r| r as f32)
                .filter(|r| (0.8..=1.4).contains(r))
                .unwrap_or(d.rate),
            barge_in: v["barge_in"].as_bool().unwrap_or(d.barge_in),
        }
    }
}

fn prefs_path(data: &std::path::Path) -> PathBuf {
    data.join(".alpha").join("desktop-voice.json")
}

/// The name `alpha.sh voices` uses for a menu label.
pub fn preview_name(label: &str) -> Option<String> {
    VOICES
        .iter()
        .find(|(l, _, _)| *l == label)
        .map(|(_, engine, voice)| format!("{engine}-{voice}"))
}

/// Whether the chosen voice has a real speaking-rate setting (matches the runtime's `supports_rate`).
pub fn supports_rate(label: &str) -> bool {
    VOICES
        .iter()
        .any(|(l, engine, _)| *l == label && matches!(*engine, "kokoro" | "supertonic"))
}

/// The first entry is what the menu shows when no choice was made; the launcher's own default decides what is spoken.
pub const VOICES: [(&str, &str, &str); 6] = [
    ("Supertonic F1", "supertonic", "F1"),
    ("Supertonic M1", "supertonic", "M1"),
    ("Pocket George", "pocket", "george"),
    ("Kokoro af_heart", "kokoro", "af_heart"),
    ("Kitten Eleanor", "kitten-mini", "Eleanor"),
    ("Kitten Danny", "kitten-mini", "Danny"),
];

/// Arguments for `alpha.sh voice`, from the prefs. Pure so it can be tested.
pub fn voice_args(data: &std::path::Path, p: &VoicePrefs) -> Vec<String> {
    let mut a = vec![
        "voice".to_string(),
        "--data".into(),
        data.display().to_string(),
        "--proactivity".into(),
        p.proactivity.clone(),
    ];
    if !p.mic.is_empty() {
        a.extend(["--mic".into(), p.mic.clone()]);
    }
    if !p.speaker.is_empty() {
        a.extend(["--speaker".into(), p.speaker.clone()]);
    }
    if let Some((_, engine, voice)) = VOICES.iter().find(|(label, _, _)| *label == p.voice) {
        a.extend([
            "--tts".into(),
            engine.to_string(),
            "--voice".into(),
            voice.to_string(),
        ]);
    }
    if !p.wake {
        a.push("--no-wake".into());
    }
    if (p.rate - 1.0).abs() > 0.01 {
        a.extend(["--rate".into(), format!("{:.2}", p.rate)]);
    }
    if p.barge_in {
        a.push("--barge-in".into());
    }
    a
}

/// A voice companion process exists that this app did not start (it would compete for the microphone).
fn external_voice_running(pattern: &str) -> bool {
    std::process::Command::new("pgrep")
        .args(["-f", pattern])
        .output()
        .map(|o| !String::from_utf8_lossy(&o.stdout).trim().is_empty())
        .unwrap_or(false)
}

/// Microphones (not monitors) as `pactl` lists them: (name, short label).
pub fn parse_sources(out: &str) -> Vec<(String, String)> {
    out.lines()
        .filter_map(|l| l.split('\t').nth(1))
        .filter(|n| !n.ends_with(".monitor"))
        .map(|n| {
            (
                n.to_string(),
                n.rsplit('.').next().unwrap_or(n).replace('_', " "),
            )
        })
        .collect()
}

/// One spoken exchange as the voice companion logged it: what was asked, the complete verified result, and the words actually spoken.
pub struct VoiceItem {
    pub question: String,
    pub result: docket_proto::api::AskResult,
    pub spoken: Vec<String>,
}

#[derive(Default)]
struct Feed {
    offset: u64,
    question: Option<String>,
    result: Option<docket_proto::api::AskResult>,
    spoken: Vec<String>,
    pub awake: bool,
    pub muted: bool,
    pub running: bool,
    /// When a companion this app does not own was last confirmed to exist.
    checked: Option<std::time::Instant>,
    /// Provisional text while the person is speaking. Replaced by the final transcript, never submitted.
    pub partial: Option<String>,
    /// Set while the microphone has stopped delivering audio, so the app never shows "listening" for a dead device.
    pub audio_problem: Option<String>,
}

/// Fold one logged event into the feed; returns a finished exchange at the end of a turn.
fn feed_event(f: &mut Feed, event: &str, data: &serde_json::Value) -> Option<VoiceItem> {
    match event {
        "session_start" => {
            *f = Feed {
                running: true,
                offset: f.offset,
                ..Feed::default()
            }
        }
        "session_end" => f.running = false,
        "audio_lost" => {
            f.audio_problem = Some(
                data["message"]
                    .as_str()
                    .unwrap_or("The microphone stopped delivering audio.")
                    .to_string(),
            )
        }
        "audio_restored" => f.audio_problem = None,
        "partial" => f.partial = data.get("text").and_then(|t| t.as_str()).map(String::from),
        "speech_started" | "utterance_audio" | "transcript_discarded" => f.partial = None,
        "wake" => f.awake = true,
        "standby" => {
            f.awake = false;
            f.partial = None;
        }
        "microphone" => f.muted = data["muted"].as_bool().unwrap_or(f.muted),
        "transcript" => {
            f.partial = None;
            f.question = data["text"].as_str().map(String::from);
        }
        "transcript_decision" => {
            if let Some(q) = data["sent"].as_str() {
                f.question = Some(q.to_string());
            }
        }
        "offer_accepted" => f.question = data["asked"].as_str().map(String::from),
        "speak" if matches!(data["kind"].as_str(), Some("answer" | "notice")) => {
            if let Some(w) = data["spoken"].as_str() {
                f.spoken.push(w.to_string());
            }
        }
        "result" => f.result = serde_json::from_value(data.clone()).ok(),
        "turn_end" => {
            let item = f.result.take().map(|result| VoiceItem {
                question: f.question.take().unwrap_or_else(|| "(spoken)".into()),
                result,
                spoken: std::mem::take(&mut f.spoken),
            });
            f.question = None;
            f.spoken.clear();
            return item;
        }
        _ => {}
    }
    None
}

/// What the last logged voice event means. `None` for events that do not change what the user sees.
pub fn state_for(event: &str, data: &serde_json::Value) -> Option<(&'static str, VoiceTone)> {
    Some(match event {
        "session_start" | "microphone" | "no_speech" | "turn_end" | "standby" => {
            ("Idle", VoiceTone::Idle)
        }
        "wake" | "speech_started" => ("Listening", VoiceTone::Active),
        "utterance_audio" => ("Transcribing", VoiceTone::Active),
        "transcript" => ("Thinking", VoiceTone::Active),
        "transcript_decision" | "utterance_held" => ("Waiting for you to confirm", VoiceTone::Warn),
        "phase" => match data.as_str().unwrap_or("") {
            "retrieving" | "reading" => ("Retrieving evidence", VoiceTone::Active),
            "validating" => ("Checking answer", VoiceTone::Active),
            _ => ("Thinking", VoiceTone::Active),
        },
        "result" | "speak" => ("Speaking", VoiceTone::Active),
        "interrupted" => ("Cancelled", VoiceTone::Warn),
        "error" => ("Error", VoiceTone::Bad),
        "session_end" => ("Off", VoiceTone::Idle),
        _ => return None,
    })
}

impl Alpha {
    pub fn from_env() -> Self {
        let saved = std::env::var_os("DOCKET_ALPHA_DATA")
            .and_then(|d| std::fs::read_to_string(prefs_path(std::path::Path::new(&d))).ok())
            .map(|t| VoicePrefs::from_json(&t))
            .unwrap_or_default();
        Self {
            banner: std::env::var("DOCKET_ALPHA_BANNER")
                .ok()
                .filter(|s| !s.trim().is_empty()),
            default_voice: std::env::var("DOCKET_DEFAULT_VOICE")
                .ok()
                .and_then(|v| {
                    VOICES
                        .iter()
                        .find(|(_, engine, voice)| v == format!("{engine} {voice}"))
                        .map(|(label, _, _)| *label)
                })
                .unwrap_or("Pocket George"),
            voice_log: std::env::var_os("DOCKET_VOICE_LOG").map(PathBuf::from),
            voice_control: std::env::var_os("DOCKET_VOICE_CONTROL").map(PathBuf::from),
            cache: Mutex::new(None),
            feed: Mutex::new(Feed::default()),
            launch: std::env::var_os("DOCKET_VOICE_LAUNCH")
                .zip(std::env::var_os("DOCKET_ALPHA_DATA"))
                .map(|(l, d)| (PathBuf::from(l), PathBuf::from(d))),
            child: Mutex::new(None),
            prefs: Mutex::new(saved),
            probe: "docket-voice-rd talk",
        }
    }

    pub fn can_launch_voice(&self) -> bool {
        self.launch.is_some()
    }

    pub fn save_prefs(&self, p: VoicePrefs) {
        if let Some((_, data)) = &self.launch {
            let _ = std::fs::write(prefs_path(data), p.to_json());
        }
        if let Ok(mut g) = self.prefs.lock() {
            *g = p;
        }
    }

    pub fn prefs(&self) -> VoicePrefs {
        self.prefs.lock().map(|p| p.clone()).unwrap_or_default()
    }

    /// Plays the pre-rendered sample sentences of a voice (no model runs).
    pub fn preview_voice(&self, label: &str) {
        let (Some((launcher, data)), Some(name)) = (&self.launch, preview_name(label)) else {
            return;
        };
        if let Ok(mut child) = std::process::Command::new(launcher)
            .args(["voices", "preview", &name, "--data"])
            .arg(data)
            .stdin(std::process::Stdio::null())
            .stdout(std::process::Stdio::null())
            .stderr(std::process::Stdio::null())
            .spawn()
        {
            std::thread::spawn(move || {
                let _ = child.wait();
            });
        }
    }

    /// What the last voice session measured and decided (`alpha.sh diag`), as text.
    pub fn diagnostics(&self) -> String {
        let Some((launcher, data)) = &self.launch else {
            return "This app was not started by the launcher.".into();
        };
        std::process::Command::new(launcher)
            .args(["diag", "--data"])
            .arg(data)
            .output()
            .map(|o| {
                String::from_utf8_lossy(if o.stdout.is_empty() {
                    &o.stderr
                } else {
                    &o.stdout
                })
                .into_owned()
            })
            .unwrap_or_else(|e| format!("Diagnostics could not run: {e}"))
    }

    /// True while the companion this app started is alive.
    pub fn owns_voice(&self) -> bool {
        let Ok(mut c) = self.child.lock() else {
            return false;
        };
        match c.as_mut().map(|ch| ch.try_wait()) {
            Some(Ok(None)) => true,
            Some(_) => {
                *c = None;
                false
            }
            None => false,
        }
    }

    /// Starts the companion unless one is already using the microphone (ours or one started from a terminal).
    pub fn start_voice(&self) -> Result<(), String> {
        let Some((launcher, data)) = &self.launch else {
            return Err("This app was not started by the launcher.".into());
        };
        if self.owns_voice() {
            return Ok(());
        }
        if external_voice_running(self.probe) {
            return Err("A voice companion is already running (started from a terminal). Stop it there first.".into());
        }
        let args = voice_args(data, &self.prefs.lock().map_err(|_| "busy")?.clone());
        let out = std::fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(data.join(".alpha").join("voice.out"))
            .ok();
        let mut cmd = std::process::Command::new(launcher);
        // Kept open in the child: the voice program takes the end of its input as a request to quit (V22).
        cmd.args(args).stdin(std::process::Stdio::piped());
        match out {
            Some(f) => {
                cmd.stdout(f.try_clone().map_err(|e| e.to_string())?)
                    .stderr(f);
            }
            None => {
                cmd.stdout(std::process::Stdio::null())
                    .stderr(std::process::Stdio::null());
            }
        }
        let child = cmd
            .spawn()
            .map_err(|e| format!("Could not start voice: {e}"))?;
        *self.child.lock().map_err(|_| "busy")? = Some(child);
        Ok(())
    }

    /// Stops only the companion this app started.
    pub fn stop_voice(&self) {
        if let Some(mut child) = self.child.lock().ok().and_then(|mut c| c.take()) {
            let _ = std::process::Command::new("kill")
                .args(["-TERM", &child.id().to_string()])
                .status();
            std::thread::spawn(move || {
                let _ = child.wait();
            });
        }
        if let Ok(mut f) = self.feed.lock() {
            f.running = false;
            f.awake = false;
        }
    }

    pub fn microphones(&self) -> Vec<(String, String)> {
        std::process::Command::new("pactl")
            .args(["list", "short", "sources"])
            .output()
            .map(|o| parse_sources(&String::from_utf8_lossy(&o.stdout)))
            .unwrap_or_default()
    }

    pub fn speakers(&self) -> Vec<(String, String)> {
        std::process::Command::new("pactl")
            .args(["list", "short", "sinks"])
            .output()
            .map(|o| parse_sources(&String::from_utf8_lossy(&o.stdout)))
            .unwrap_or_default()
    }

    pub fn voice_enabled(&self) -> bool {
        self.voice_log.is_some()
    }

    /// New finished voice exchanges since the last call. The log is the companion's own record; nothing is guessed.
    pub fn poll_voice(&self) -> Vec<VoiceItem> {
        use std::io::{Read, Seek, SeekFrom};
        let (Some(path), Ok(mut feed)) = (self.voice_log.as_ref(), self.feed.lock()) else {
            return Vec::new();
        };
        let Ok(mut f) = std::fs::File::open(path) else {
            return Vec::new();
        };
        let len = f.metadata().map(|m| m.len()).unwrap_or(0);
        if len < feed.offset {
            *feed = Feed::default(); // a new session truncated the log
        }
        if len == feed.offset || f.seek(SeekFrom::Start(feed.offset)).is_err() {
            return Vec::new();
        }
        let mut text = String::new();
        if f.read_to_string(&mut text).is_err() {
            return Vec::new();
        }
        // Only whole lines: a half-written one is read next time.
        let end = text.rfind('\n').map(|i| i + 1).unwrap_or(0);
        feed.offset += end as u64;
        let mut out = Vec::new();
        for line in text[..end].lines() {
            if let Ok(v) = serde_json::from_str::<serde_json::Value>(line) {
                let ev = v.get("event").and_then(|e| e.as_str()).unwrap_or("");
                if let Some(item) = feed_event(
                    &mut feed,
                    ev,
                    v.get("data").unwrap_or(&serde_json::Value::Null),
                ) {
                    out.push(item);
                }
            }
        }
        out
    }

    /// (awake, microphone muted, companion running), from the log.
    pub fn voice_flags(&self) -> (bool, bool, bool) {
        let owned = self.owns_voice();
        let Ok(mut f) = self.feed.lock() else {
            return Default::default();
        };
        // A killed companion never logs its end, so a log alone does not show that one is running.
        if f.running
            && !owned
            && f.checked
                .is_none_or(|t| t.elapsed() > std::time::Duration::from_secs(2))
        {
            f.checked = Some(std::time::Instant::now());
            if !external_voice_running(self.probe) {
                (f.running, f.awake) = (false, false);
            }
        }
        (f.awake, f.muted, f.running)
    }

    /// What the companion currently thinks it hears, while a person is speaking (provisional).
    /// A device problem the companion reported (microphone lost), until audio resumes.
    pub fn voice_problem(&self) -> Option<String> {
        self.feed.lock().ok().and_then(|f| f.audio_problem.clone())
    }

    pub fn voice_partial(&self) -> Option<String> {
        self.feed.lock().ok().and_then(|f| f.partial.clone())
    }

    pub fn can_control_voice(&self) -> bool {
        self.voice_control.is_some()
    }

    /// "m" mutes or unmutes, "x" stops speaking: one line appended to the file the companion watches.
    pub fn voice_command(&self, cmd: &str) {
        if let Some(p) = &self.voice_control {
            use std::io::Write;
            if let Ok(mut f) = std::fs::OpenOptions::new()
                .create(true)
                .append(true)
                .open(p)
            {
                let _ = writeln!(f, "{cmd}");
            }
        }
    }

    /// The voice companion's current state, from the tail of its log (re-read at most every 400 ms).
    pub fn voice_state(&self) -> Option<(String, VoiceTone)> {
        let path = self.voice_log.as_ref()?;
        let mut cache = self.cache.lock().ok()?;
        if let Some((at, v)) = cache.as_ref() {
            if at.elapsed() < Duration::from_millis(400) {
                return v.clone();
            }
        }
        let v = read_state(path);
        *cache = Some((Instant::now(), v.clone()));
        v
    }
}

fn read_state(path: &std::path::Path) -> Option<(String, VoiceTone)> {
    use std::io::{Read, Seek, SeekFrom};
    let mut f = std::fs::File::open(path).ok()?;
    let meta = f.metadata().ok()?;
    let len = meta.len();
    if len == 0 {
        return Some(("Not running".into(), VoiceTone::Idle));
    }
    f.seek(SeekFrom::Start(len.saturating_sub(16 * 1024)))
        .ok()?;
    let mut tail = String::new();
    f.read_to_string(&mut tail).ok()?;
    let mut state = None;
    for line in tail.lines().rev() {
        let Ok(v) = serde_json::from_str::<serde_json::Value>(line) else {
            continue;
        };
        let ev = v.get("event").and_then(|e| e.as_str()).unwrap_or("");
        if let Some(s) = state_for(ev, v.get("data").unwrap_or(&serde_json::Value::Null)) {
            state = Some(s);
            break;
        }
    }
    let (label, tone) = state?;
    // A log nobody has written to for a while belongs to a companion that is not running.
    let stale = meta
        .modified()
        .ok()
        .and_then(|m| SystemTime::now().duration_since(m).ok())
        .is_some_and(|d| d > Duration::from_secs(300));
    if stale || label == "Off" {
        return Some(("Not running".into(), VoiceTone::Idle));
    }
    Some((label.into(), tone))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn a_launched_voice_program_is_not_handed_a_closed_input() {
        use std::os::unix::fs::PermissionsExt;
        let dir = std::env::temp_dir().join(format!("voice-stdin-{}", std::process::id()));
        std::fs::create_dir_all(dir.join(".alpha")).unwrap();
        // Stands in for the runtime, which quits when its input ends: it notes that and nothing else.
        let launcher = dir.join("launch.sh");
        std::fs::write(
            &launcher,
            format!(
                "#!/bin/sh\necho up > {0}/up\ncat > /dev/null\necho eof > {0}/eof\n",
                dir.display()
            ),
        )
        .unwrap();
        std::fs::set_permissions(&launcher, std::fs::Permissions::from_mode(0o700)).unwrap();
        let mut alpha = Alpha::from_env();
        alpha.launch = Some((launcher, dir.clone()));
        alpha.probe = Box::leak(
            format!(
                "no-voice-program-{}-{:?}",
                std::process::id(),
                std::time::Instant::now()
            )
            .into_boxed_str(),
        );
        alpha.start_voice().unwrap();
        for _ in 0..100 {
            if dir.join("up").is_file() {
                break;
            }
            std::thread::sleep(std::time::Duration::from_millis(20));
        }
        std::thread::sleep(std::time::Duration::from_millis(300));
        assert!(
            dir.join("up").is_file() && !dir.join("eof").exists(),
            "its input ended"
        );
        alpha.stop_voice();
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn real_events_map_to_states() {
        assert_eq!(state_for("wake", &json!(null)).unwrap().0, "Listening");
        assert_eq!(
            state_for("utterance_audio", &json!(null)).unwrap().0,
            "Transcribing"
        );
        assert_eq!(
            state_for("phase", &json!("retrieving")).unwrap().0,
            "Retrieving evidence"
        );
        assert_eq!(
            state_for("phase", &json!("answering")).unwrap().0,
            "Thinking"
        );
        assert_eq!(state_for("speak", &json!(null)).unwrap().0, "Speaking");
        assert_eq!(
            state_for("interrupted", &json!(null)).unwrap().0,
            "Cancelled"
        );
        assert_eq!(state_for("error", &json!(null)).unwrap().1, VoiceTone::Bad);
        assert!(state_for("something_else", &json!(null)).is_none());
    }

    #[test]
    fn a_turn_becomes_one_exchange_with_the_words_that_were_spoken() {
        let mut f = Feed::default();
        let steps = [
            ("session_start", json!({})),
            ("wake", json!({})),
            (
                "transcript",
                json!({"text": "What is the difference between them?", "raw_transcript": "Hey Kivon, what is the difference between them?"}),
            ),
            (
                "result",
                json!({"answer": "- a\nDifference: -750 USD", "abstained": false, "citations": [], "timings": {"total_s": 2.6}}),
            ),
            (
                "speak",
                json!({"kind": "progress", "spoken": "Let me check."}),
            ),
            (
                "speak",
                json!({"kind": "answer", "spoken": "April's revenue was 750 dollars higher than March's."}),
            ),
        ];
        for (e, d) in steps {
            assert!(feed_event(&mut f, e, &d).is_none());
        }
        assert!(f.awake && f.running);
        let item = feed_event(&mut f, "turn_end", &json!({})).unwrap();
        assert_eq!(item.question, "What is the difference between them?");
        assert_eq!(
            item.spoken,
            ["April's revenue was 750 dollars higher than March's."]
        );
        assert!(item.result.answer.contains("-750"));
        assert!(
            feed_event(&mut f, "turn_end", &json!({})).is_none(),
            "nothing is repeated"
        );
        feed_event(&mut f, "microphone", &json!({"muted": true}));
        feed_event(&mut f, "standby", &json!({}));
        assert!(f.muted && !f.awake);
    }
}

/// One stored conversation, as the gateway lists it.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct ConvInfo {
    pub id: String,
    pub title: String,
    pub turns: u64,
}

/// The gateway's answer to a conversation command: the list, which one is current and, when it changed, its stored turns.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct ConvState {
    pub current: Option<String>,
    pub list: Vec<ConvInfo>,
    /// (question, answer as shown) of the current conversation. Citations are references only: the evidence text is
    /// fetched again from the daemon, which applies its own authorization, when one is opened.
    pub turns: Vec<(String, docket_proto::api::AskResult)>,
    /// What was said aloud for each turn (aligned with `turns`; empty for typed turns) and whether playback was cut short.
    /// It is what the voice runtime reported speaking, shown as a caption; it is never evidence.
    pub spoken: Vec<(Vec<String>, bool)>,
    /// The daemon task each stored turn came from (aligned with `turns`), so a citation can be opened again after the screen
    /// is rebuilt from the record. `None` for a turn with no task.
    pub tasks: Vec<Option<String>>,
    pub has_turns: bool,
    /// Kernel mode: changes whenever the current conversation or its finished turns do.
    pub stamp: String,
}

pub fn parse_conversations(v: &serde_json::Value) -> Result<ConvState, String> {
    if let Some(e) = v.get("error") {
        return Err(e
            .as_str()
            .unwrap_or("the conversation could not be changed")
            .to_string());
    }
    let text = |x: &serde_json::Value, k: &str| {
        x.get(k).and_then(|s| s.as_str()).unwrap_or("").to_string()
    };
    let list = v["conversations"]
        .as_array()
        .map(|a| {
            a.iter()
                .map(|c| ConvInfo {
                    id: text(c, "id"),
                    title: text(c, "title"),
                    turns: c["turns"].as_u64().unwrap_or(0),
                })
                .collect()
        })
        .unwrap_or_default();
    let mut turns = Vec::new();
    let mut spoken = Vec::new();
    let mut tasks = Vec::new();
    for t in v["turns"].as_array().into_iter().flatten() {
        let citations = t["citations"]
            .as_array()
            .into_iter()
            .flatten()
            .map(|c| docket_proto::api::Citation {
                label: text(c, "label"),
                source_display_name: text(c, "source_display_name"),
                chunk_id: text(c, "chunk_id"),
                excerpt: text(c, "excerpt"),
                source_id: c
                    .get("source_id")
                    .and_then(|s| s.as_str())
                    .map(String::from),
                evidence_version_id: c
                    .get("evidence_version_id")
                    .and_then(|s| s.as_str())
                    .map(String::from),
                ..Default::default()
            })
            .collect();
        tasks.push(t["task_id"].as_str().map(String::from));
        spoken.push((
            t["spoken"]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(|x| x.as_str().map(String::from))
                .collect(),
            t["interrupted"].as_bool().unwrap_or(false),
        ));
        turns.push((
            text(t, "question"),
            docket_proto::api::AskResult {
                answer: text(t, "answer"),
                abstained: t["abstained"].as_bool().unwrap_or(false),
                citations,
                answer_outcome: t["answer_outcome"].as_str().map(String::from),
                ..Default::default()
            },
        ));
    }
    Ok(ConvState {
        current: v["current"].as_str().map(String::from),
        list,
        has_turns: v.get("turns").is_some(),
        turns,
        spoken,
        tasks,
        stamp: v["stamp"].as_str().unwrap_or("").to_string(),
    })
}

impl Alpha {
    /// Whether this app was started by the alpha launcher (its socket is the KIVON gateway, which stores conversations).
    pub fn is_alpha(&self) -> bool {
        self.banner.is_some()
    }

    /// After switching conversations: what the voice companion logged so far belongs to the old one.
    pub fn skip_voice_log(&self) {
        if let (Some(path), Ok(mut feed)) = (self.voice_log.as_ref(), self.feed.lock()) {
            feed.offset = std::fs::metadata(path).map(|m| m.len()).unwrap_or(0);
        }
    }
}

#[cfg(test)]
mod conversation_tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn stored_turns_become_answers_with_reference_only_citations() {
        let v = json!({"current": "c1", "conversations": [{"id": "c1", "title": "Revenue", "turns": 1}],
            "turns": [{"question": "March?", "answer": "10450 USD", "abstained": false,
                       "citations": [{"label": "[A.xlsx #chk_1]", "source_display_name": "A.xlsx", "chunk_id": "chk_1", "source_id": "s", "evidence_version_id": "e"}]}]});
        let s = parse_conversations(&v).unwrap();
        assert_eq!(s.current.as_deref(), Some("c1"));
        assert_eq!(s.list[0].title, "Revenue");
        assert_eq!(s.turns[0].0, "March?");
        assert_eq!(s.turns[0].1.citations[0].chunk_id, "chk_1");
        assert!(
            s.turns[0].1.citations[0].excerpt.is_empty(),
            "evidence text is never restored from storage"
        );
        assert!(parse_conversations(&json!({"error": "no such conversation"})).is_err());
        assert_eq!(
            s.spoken[0],
            (vec![], false),
            "a typed turn has no spoken wording"
        );
    }

    #[test]
    fn spoken_wording_and_interruption_are_restored() {
        let v = json!({"current": "c1", "conversations": [], "turns": [
            {"question": "q", "answer": "a", "abstained": false, "citations": [], "spoken": ["April was 750 higher."], "interrupted": true},
            {"question": "q2", "answer": "a2", "abstained": false, "citations": []}]});
        let s = parse_conversations(&v).unwrap();
        assert_eq!(
            s.spoken[0],
            (vec!["April was 750 higher.".to_string()], true)
        );
        assert_eq!(s.spoken[1], (vec![], false));
    }
}

impl Drop for Alpha {
    fn drop(&mut self) {
        self.stop_voice();
    }
}

#[cfg(test)]
mod voice_launch_tests {
    use super::*;

    #[test]
    fn arguments_follow_the_prefs_and_only_known_voices_are_passed() {
        let mut p = VoicePrefs::default();
        let a = voice_args(std::path::Path::new("/d"), &p);
        assert_eq!(a, ["voice", "--data", "/d", "--proactivity", "low"]);
        p.mic = "usb mic".into();
        p.voice = "Kokoro af_heart".into();
        p.proactivity = "balanced".into();
        p.wake = false;
        let fast = VoicePrefs {
            voice: "Supertonic F1".into(),
            rate: 1.2,
            barge_in: true,
            ..p.clone()
        };
        let b = voice_args(std::path::Path::new("/d"), &fast);
        assert!(
            b.windows(2).any(|w| w == ["--rate", "1.20"]) && b.contains(&"--barge-in".to_string())
        );
        assert!(supports_rate("Supertonic F1") && !supports_rate("Pocket George"));
        let a = voice_args(std::path::Path::new("/d"), &p);
        assert!(
            a.windows(2).any(|w| w == ["--tts", "kokoro"])
                && a.windows(2).any(|w| w == ["--voice", "af_heart"])
        );
        assert!(
            a.contains(&"--no-wake".to_string()) && a.windows(2).any(|w| w == ["--mic", "usb mic"])
        );
        p.voice = "rm -rf /".into();
        assert!(!voice_args(std::path::Path::new("/d"), &p).contains(&"--tts".to_string()));
    }

    #[test]
    fn microphones_exclude_monitors() {
        let out = "1\talsa_output.pci.analog-stereo.monitor\tPipeWire\ts32le\tSUSPENDED\n2\talsa_input.usb-Blue_Yeti.analog-stereo\tPipeWire\ts16le\tRUNNING\n";
        let m = parse_sources(out);
        assert_eq!(m.len(), 1);
        assert!(m[0].0.contains("Blue_Yeti"));
    }

    #[test]
    fn without_the_launcher_nothing_can_start() {
        let a = Alpha {
            default_voice: "Pocket George",
            banner: None,
            voice_log: None,
            voice_control: None,
            cache: Mutex::new(None),
            feed: Mutex::new(Feed::default()),
            launch: None,
            child: Mutex::new(None),
            prefs: Mutex::new(VoicePrefs::default()),
            probe: "never-matches-anything-xyz",
        };
        assert!(a.start_voice().is_err());
        assert!(!a.owns_voice());
    }

    #[test]
    fn the_desktop_owns_one_companion_and_stops_only_that_one() {
        use std::os::unix::fs::PermissionsExt;
        let dir = std::env::temp_dir().join(format!("alpha-launch-{}", std::process::id()));
        std::fs::create_dir_all(dir.join(".alpha")).unwrap();
        let stub = dir.join("alpha.sh");
        std::fs::write(
            &stub,
            "#!/bin/sh\necho \"$@\" > \"$(dirname \"$0\")/args.txt\"\nexec sleep 300\n",
        )
        .unwrap();
        std::fs::set_permissions(&stub, std::fs::Permissions::from_mode(0o755)).unwrap();
        let a = Alpha {
            default_voice: "Pocket George",
            banner: None,
            voice_log: None,
            voice_control: None,
            cache: Mutex::new(None),
            feed: Mutex::new(Feed::default()),
            launch: Some((stub.clone(), dir.clone())),
            child: Mutex::new(None),
            prefs: Mutex::new(VoicePrefs::default()),
            probe: "never-matches-anything-xyz",
        };
        a.start_voice().unwrap();
        assert!(a.owns_voice());
        a.start_voice().unwrap(); // a second start is a no-op, not a second microphone consumer
        std::thread::sleep(Duration::from_millis(300));
        assert!(std::fs::read_to_string(dir.join("args.txt"))
            .unwrap()
            .starts_with("voice --data"));
        let pid = a.child.lock().unwrap().as_ref().unwrap().id();
        a.stop_voice();
        std::thread::sleep(Duration::from_millis(300));
        assert!(!a.owns_voice());
        assert!(
            !std::path::Path::new(&format!("/proc/{pid}")).exists(),
            "the companion it started is gone"
        );
        let _ = std::fs::remove_dir_all(&dir);
    }
}

#[cfg(test)]
mod partial_tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn provisional_text_is_replaced_by_the_final_transcript_and_never_becomes_a_message() {
        let mut f = Feed::default();
        assert!(feed_event(&mut f, "session_start", &json!({})).is_none());
        assert!(feed_event(
            &mut f,
            "partial",
            &json!({"text": "what is the dif", "provisional": true})
        )
        .is_none());
        assert_eq!(f.partial.as_deref(), Some("what is the dif"));
        feed_event(
            &mut f,
            "partial",
            &json!({"text": "what is the difference between"}),
        );
        assert_eq!(f.partial.as_deref(), Some("what is the difference between"));
        feed_event(&mut f, "utterance_audio", &json!({}));
        assert_eq!(f.partial, None, "the final recognition replaces it");
        feed_event(
            &mut f,
            "audio_lost",
            &json!({"message": "No audio from the microphone."}),
        );
        assert_eq!(
            f.audio_problem.as_deref(),
            Some("No audio from the microphone.")
        );
        feed_event(&mut f, "audio_restored", &json!({}));
        assert_eq!(f.audio_problem, None);
        feed_event(&mut f, "partial", &json!({"text": "stale"}));
        feed_event(&mut f, "speech_started", &json!({}));
        assert_eq!(f.partial, None, "a new utterance starts clean");
    }
}

#[cfg(test)]
mod pref_tests {
    use super::*;

    #[test]
    fn saved_choices_round_trip_and_bad_values_fall_back() {
        let p = VoicePrefs {
            mic: "usb".into(),
            speaker: "hdmi".into(),
            voice: "Kokoro af_heart".into(),
            proactivity: "off".into(),
            wake: false,
            rate: 1.2,
            barge_in: true,
        };
        assert_eq!(VoicePrefs::from_json(&p.to_json()), p);
        assert_eq!(VoicePrefs::from_json("not json"), VoicePrefs::default());
        let odd =
            VoicePrefs::from_json(r#"{"voice": "rm -rf /", "proactivity": "max", "wake": "yes"}"#);
        assert_eq!(odd, VoicePrefs::default());
        assert_eq!(
            preview_name("Kitten Eleanor").as_deref(),
            Some("kitten-mini-Eleanor")
        );
        assert_eq!(
            preview_name("Pocket George").as_deref(),
            Some("pocket-george")
        );
        assert_eq!(preview_name("x"), None);
    }
}
