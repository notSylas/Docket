//! When may speech become a request? The listening modes, the short windows in which the next thing said is taken without
//! the wake phrase, and the state file the desktop reads. Interface: voice/LISTENING.md.
use std::path::PathBuf;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use serde_json::json;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Base {
    Wake,
    Ptt,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Mode {
    Wake,
    Ptt,
    /// Every utterance is a request until the deadline (None only for the development option `--wake off`).
    Continuous { until: Option<Instant>, back: Base },
    Off,
}

pub const CONTINUOUS_DEFAULT_S: u64 = 120;
pub const CONTINUOUS_MAX_S: u64 = 600;
/// After a bare "Hey Kivon" or a name interruption: how long the request may take to begin.
pub const ACTIVATION: Duration = Duration::from_secs(8);
/// After the assistant has asked something: how long a short answer is taken without the wake phrase.
pub const REPLY_WINDOW: Duration = Duration::from_secs(10);

impl Mode {
    pub fn name(&self) -> &'static str {
        match self {
            Mode::Wake => "wake",
            Mode::Ptt => "ptt",
            Mode::Continuous { .. } => "continuous",
            Mode::Off => "off",
        }
    }

    fn base(&self) -> Base {
        match self {
            Mode::Ptt => Base::Ptt,
            Mode::Continuous { back, .. } => *back,
            _ => Base::Wake,
        }
    }

    /// A control line, `mode ...`. None: not understood, nothing changes.
    pub fn command(&self, line: &str, now: Instant) -> Option<Mode> {
        let mut w = line.split_whitespace();
        if w.next() != Some("mode") {
            return None;
        }
        let next = match w.next()? {
            "wake" => Mode::Wake,
            "ptt" => Mode::Ptt,
            "off" | "disabled" => Mode::Off,
            "continuous" => {
                let s = w.next().map_or(Some(CONTINUOUS_DEFAULT_S), |x| x.parse::<u64>().ok())?.clamp(1, CONTINUOUS_MAX_S);
                Mode::Continuous { until: Some(now + Duration::from_secs(s)), back: self.base() }
            }
            _ => return None,
        };
        w.next().is_none().then_some(next)
    }

    /// A continuous session that has run out goes back to the mode it came from.
    pub fn expired(&self, now: Instant) -> Option<Mode> {
        match self {
            Mode::Continuous { until: Some(t), back } if now >= *t => Some(match back {
                Base::Wake => Mode::Wake,
                Base::Ptt => Mode::Ptt,
            }),
            _ => None,
        }
    }

    pub fn ended(&self) -> Mode {
        match self {
            Mode::Continuous { back: Base::Ptt, .. } => Mode::Ptt,
            Mode::Continuous { .. } => Mode::Wake,
            m => *m,
        }
    }

    pub fn remaining_s(&self, now: Instant) -> Option<u64> {
        match self {
            Mode::Continuous { until: Some(t), .. } => Some(t.saturating_duration_since(now).as_secs_f64().ceil() as u64),
            _ => None,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum State {
    Disabled,
    Standby,
    Activated,
    Processing,
    Speaking,
    Interrupting,
    Cancelled,
}

impl State {
    pub fn name(&self) -> &'static str {
        match self {
            State::Disabled => "disabled",
            State::Standby => "standby",
            State::Activated => "activated",
            State::Processing => "processing",
            State::Speaking => "speaking",
            State::Interrupting => "interrupting",
            State::Cancelled => "cancelled",
        }
    }
}

/// What is really happening to the audio. Levels and flags only: no audio and no words go into the state file.
#[derive(Default, Clone, PartialEq)]
pub struct Telemetry {
    /// Audio frames are arriving from the microphone right now.
    pub capture: bool,
    /// A request opened by talking is in progress.
    pub ptt: bool,
    /// The person muted the microphone. Kept apart from the mode, which stays what it was.
    pub muted: bool,
    /// Input level in dBFS, only while what is captured is being listened to.
    pub level_db: Option<i32>,
    /// Level of what is being sent to the loudspeaker, only while it is audible.
    pub output_db: Option<i32>,
    /// "speech" (someone is being heard) or "transcribing".
    pub phase: Option<&'static str>,
    /// (code, sentence for a person).
    pub fault: Option<(&'static str, String)>,
    /// (when, outcome, the request) for the last speech that was recognised.
    pub heard: Option<(u64, &'static str, String)>,
    /// Provisional words of the push-to-talk request being spoken. Shown, never acted on.
    pub partial: Option<String>,
    /// A short sentence worth showing that is not a fault.
    pub notice: Option<String>,
    /// A request held because it may have been misheard: what is proposed, and the other reading.
    pub asking: Option<(String, Option<String>)>,
}

/// Levels are published at most this often; anything else that changes goes out at once.
const LEVEL_EVERY: Duration = Duration::from_millis(66);

const PUBLISH_GIVE_UP: Duration = Duration::from_secs(3);

/// The state holds what was last heard: only its owner may read it.
fn write_private(path: &std::path::Path, text: &str) -> std::io::Result<()> {
    use std::io::Write;
    use std::os::unix::fs::OpenOptionsExt;
    let mut f = std::fs::OpenOptions::new().create(true).write(true).truncate(true).mode(0o600).custom_flags(libc::O_NOFOLLOW).open(path)?;
    f.write_all(text.as_bytes())
}

/// Writes the state file: on every change, and every 2 s so that a reader can tell the program is alive.
#[derive(Default)]
pub struct Publisher {
    path: Option<PathBuf>,
    last: Option<(State, &'static str)>,
    written: Option<Instant>,
    /// Since when every write has failed.
    failing: Option<Instant>,
    pub telemetry: Telemetry,
    sent: Telemetry,
}

impl Publisher {
    pub fn new(path: Option<&str>) -> Self {
        let mut p = Publisher::default();
        p.path = path.map(PathBuf::from);
        p
    }

    /// Writing has failed for long enough that readers have given the state up.
    pub fn broken(&self) -> bool {
        self.failing.is_some_and(|t| t.elapsed() > PUBLISH_GIVE_UP)
    }

    /// Returns true when the state or mode changed (the caller logs it).
    pub fn set(&mut self, state: State, mode: Mode) -> bool {
        let now = Instant::now();
        let changed = self.last != Some((state, mode.name()));
        let t = &self.telemetry;
        let told = t.capture != self.sent.capture || t.ptt != self.sent.ptt || t.muted != self.sent.muted || t.phase != self.sent.phase || t.fault != self.sent.fault || t.heard != self.sent.heard || t.partial != self.sent.partial || t.notice != self.sent.notice || t.asking != self.sent.asking
            || t.level_db.is_some() != self.sent.level_db.is_some() || t.output_db.is_some() != self.sent.output_db.is_some();
        let every = if *t == self.sent { Duration::from_secs(1) } else { LEVEL_EVERY };
        if !changed && !told && self.written.is_some_and(|w| now.duration_since(w) < every) {
            return false;
        }
        self.sent = t.clone();
        self.last = Some((state, mode.name()));
        self.written = Some(now);
        if let Some(path) = &self.path {
            let ms = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_millis() as u64).unwrap_or(0);
            let text = json!({"version": 1, "state": state.name(), "mode": mode.name(), "continuous_remaining_s": mode.remaining_s(now),
                              "pid": std::process::id(), "updated_ms": ms, "capture": t.capture, "ptt": t.ptt, "muted": t.muted, "level_db": t.level_db,
                              "output_db": t.output_db, "phase": t.phase, "partial": t.partial, "notice": t.notice,
                              "asking": t.asking.as_ref().map(|(proposed, other)| json!({"proposed": proposed, "other": other})),
                              "error": t.fault.as_ref().map(|(code, message)| json!({"code": code, "message": message})),
                              "heard": t.heard.as_ref().map(|(at, outcome, text)| json!({"at": at, "outcome": outcome, "text": text}))}).to_string();
            let tmp = path.with_extension("tmp");
            if let Some(dir) = path.parent() {
                let _ = std::fs::create_dir_all(dir);
            }
            // Tried again at the next write: one failure must not leave the window blind for the rest of the session.
            match write_private(&tmp, &text).and_then(|_| std::fs::rename(&tmp, path)) {
                Ok(()) => self.failing = None,
                Err(e) => {
                    if self.failing.is_none() {
                        eprintln!("cannot write the listening state to {}: {e}", path.display());
                        self.failing = Some(now);
                    }
                }
            }
        }
        changed
    }
}

impl Drop for Publisher {
    fn drop(&mut self) {
        self.last = None;
        self.written = None;
        self.telemetry = Telemetry::default();
        self.set(State::Disabled, Mode::Off);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn modes_change_only_on_whole_known_commands_and_continuous_is_bounded() {
        let now = Instant::now();
        let m = Mode::Wake;
        assert_eq!(m.command("mode ptt", now), Some(Mode::Ptt));
        assert_eq!(m.command("mode off", now), Some(Mode::Off));
        for bad in ["mode", "mode always", "mode continuous forever", "mode wake please", "ptt start", ""] {
            assert_eq!(m.command(bad, now), None, "{bad}");
        }
        let c = Mode::Ptt.command("mode continuous 99999", now).unwrap();
        assert_eq!(c.remaining_s(now), Some(CONTINUOUS_MAX_S));
        assert_eq!(c.expired(now), None);
        assert_eq!(c.expired(now + Duration::from_secs(CONTINUOUS_MAX_S)), Some(Mode::Ptt));
        assert_eq!(c.ended(), Mode::Ptt);
        assert_eq!(m.command("mode continuous", now).unwrap().remaining_s(now), Some(CONTINUOUS_DEFAULT_S));
    }

    #[test]
    fn nothing_that_was_said_is_left_in_the_state_file_after_a_normal_end() {
        use std::os::unix::fs::PermissionsExt;
        let path = std::env::temp_dir().join(format!("voice-state-clear-{}.json", std::process::id()));
        let mut p = Publisher::new(path.to_str());
        p.telemetry.partial = Some("the payroll figure".into());
        p.telemetry.heard = Some((1, "taken", "what is the payroll figure".into()));
        p.telemetry.asking = Some(("pay the invoice".into(), None));
        p.set(State::Activated, Mode::Ptt);
        assert!(std::fs::read_to_string(&path).unwrap().contains("payroll"));
        assert_eq!(std::fs::metadata(&path).unwrap().permissions().mode() & 0o777, 0o600);
        drop(p);
        let after = std::fs::read_to_string(&path).unwrap();
        assert!(!after.contains("payroll") && !after.contains("invoice"), "{after}");
        std::fs::remove_file(&path).unwrap();
    }

    #[test]
    fn a_failed_write_is_retried_and_only_a_lasting_one_counts() {
        let dir = std::env::temp_dir().join(format!("voice-state-fail-{}", std::process::id()));
        std::fs::write(&dir, "a file where the folder should be").unwrap();
        let path = dir.join("state.json");
        let mut p = Publisher::new(path.to_str());
        p.set(State::Standby, Mode::Wake);
        assert!(!p.broken(), "one failure is not yet a fault");
        std::fs::remove_file(&dir).unwrap();
        p.set(State::Activated, Mode::Wake);
        assert!(path.is_file() && p.failing.is_none());
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn the_state_file_is_complete_json_and_says_disabled_at_the_end() {
        let path = std::env::temp_dir().join(format!("voice-state-test-{}.json", std::process::id()));
        {
            let mut p = Publisher::new(path.to_str());
            assert!(p.set(State::Standby, Mode::Wake));
            assert!(!p.set(State::Standby, Mode::Wake));
            let v: serde_json::Value = serde_json::from_str(&std::fs::read_to_string(&path).unwrap()).unwrap();
            assert_eq!((v["state"].as_str(), v["mode"].as_str(), v["version"].as_u64()), (Some("standby"), Some("wake"), Some(1)));
        }
        let v: serde_json::Value = serde_json::from_str(&std::fs::read_to_string(&path).unwrap()).unwrap();
        assert_eq!(v["state"], "disabled");
        let _ = std::fs::remove_file(path);
    }
}
