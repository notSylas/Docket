//! Turn identity, cancellation and the structured event log.
use std::fs::File;
use std::io::Write;
use std::os::fd::{AsFd, AsRawFd, OwnedFd};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Instant;

use serde_json::{json, Value};

use crate::turn_policy::{Phase, PhaseMachine, TurnTiming};

#[derive(Default)]
pub struct Cancel {
    flag: AtomicBool,
    socks: Mutex<Vec<OwnedFd>>,
}

impl Cancel {
    /// Works for TCP and Unix sockets alike.
    pub fn register(&self, s: &impl AsFd) -> std::io::Result<()> {
        let mut socks = self.socks.lock().unwrap();
        if self.is_cancelled() {
            return Err(std::io::Error::new(std::io::ErrorKind::Interrupted, "turn cancelled"));
        }
        socks.push(s.as_fd().try_clone_to_owned()?);
        Ok(())
    }
    pub fn cancel(&self) {
        let socks = self.socks.lock().unwrap();
        self.flag.store(true, Ordering::SeqCst);
        for s in socks.iter() {
            // SAFETY: the descriptor is owned by this list for as long as it is in it.
            unsafe { libc::shutdown(s.as_raw_fd(), libc::SHUT_RDWR) };
        }
    }
    pub fn is_cancelled(&self) -> bool {
        self.flag.load(Ordering::SeqCst)
    }
}

pub struct Turn {
    pub id: u64,
    pub cancel: Cancel,
}

pub struct Events {
    /// The request's audio is being turned into words.
    pub transcribing: std::sync::atomic::AtomicBool,
    /// Why audio or the last turn failed, for the state file. Cleared when it works again.
    pub fault: Mutex<Option<(&'static str, String)>>,
    /// Something the person should know that is not a fault (a different device is in use, a request was cut short).
    pub notice: Mutex<Option<(Instant, String)>>,
    /// The last thing that reached recognition: (when, "taken" | "not_addressed" | "no_speech", the request if taken).
    pub heard: Mutex<Option<(u64, &'static str, String)>>,
    t0: Instant,
    current: AtomicU64,
    next: AtomicU64,
    pub stale_rejected: AtomicU64,
    log: Mutex<Option<(std::path::PathBuf, File)>>,
    tap: Mutex<Option<crossbeam_channel::Sender<(u64, String, Value)>>>,
    pub verbose: bool,
    /// The conversation's turn-taking phase, as the production path moves through it (turn_policy::PhaseMachine).
    phases: Mutex<PhaseMachine>,
    /// Stamps of the utterance being heard, then of the turn started from it (turn_policy::TurnTiming).
    timing: Mutex<(Option<TurnTiming>, Option<(u64, TurnTiming)>)>,
}

/// The moments of a turn that are recorded. Absolute time is taken here, on the session clock.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Stage {
    SpeechStart,
    SpeechEnd,
    EndpointDecided,
    AsrFinal,
    Intent,
    FirstToken,
    TtsFirstAudio,
}

/// A log this long is set aside and a new one begun; with the one kept, twice this is the most ever held.
const LOG_CAP: u64 = 8 << 20;

/// A new log for the owner only. What was there is kept once, as `<name>.1`: restarting to recover from a fault must not
/// destroy the record of it (V63). Append mode: the gateway empties the file when a document is removed, and later lines must
/// start at the new end.
fn open_log(path: &std::path::Path) -> std::io::Result<File> {
    use std::os::unix::fs::{OpenOptionsExt, PermissionsExt};
    if std::fs::metadata(path).is_ok_and(|m| m.len() > 0) {
        let mut kept = path.as_os_str().to_owned();
        kept.push(".1");
        std::fs::rename(path, &kept)?;
        std::fs::set_permissions(&kept, std::fs::Permissions::from_mode(0o600))?;
    }
    File::options().create(true).append(true).mode(0o600).open(path)
}

impl Events {
    pub fn new(log: Option<&str>, verbose: bool) -> anyhow::Result<Arc<Self>> {
        Ok(Arc::new(Events {
            t0: Instant::now(),
            current: AtomicU64::new(0),
            next: AtomicU64::new(1),
            stale_rejected: AtomicU64::new(0),
            // Append mode: the gateway empties this file when a document is removed, and later lines must start at the new end.
            log: Mutex::new(log.map(|p| open_log(std::path::Path::new(p)).map(|f| (p.into(), f))).transpose()?),
            tap: Mutex::new(None),
            verbose,
            phases: Mutex::new(PhaseMachine::new()),
            timing: Mutex::new((None, None)),
            transcribing: Default::default(),
            fault: Mutex::new(None),
            heard: Mutex::new(None),
            notice: Mutex::new(None),
        }))
    }

    /// Publish a notice for the window; it is shown for a short while.
    pub fn say_on_screen(&self, text: &str) {
        *self.notice.lock().unwrap() = Some((Instant::now(), text.to_string()));
        self.emit(0, "notice", json!(text));
    }

    /// Tell the window what became of speech. Words are kept only for a request that was actually taken.
    pub fn note_heard(&self, outcome: &'static str, text: &str) {
        let at = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_or(0, |d| d.as_millis() as u64);
        *self.heard.lock().unwrap() = Some((at, outcome, text.chars().take(300).collect()));
    }

    pub fn new_turn(&self) -> Arc<Turn> {
        let id = self.next.fetch_add(1, Ordering::SeqCst);
        self.current.store(id, Ordering::SeqCst);
        Arc::new(Turn { id, cancel: Cancel::default() })
    }

    /// Cancel a turn: nothing it produces after this is accepted.
    pub fn cancel_turn(&self, t: &Turn) {
        let _ = self.current.compare_exchange(t.id, 0, Ordering::SeqCst, Ordering::SeqCst);
        t.cancel.cancel();
    }

    /// Observe events as they are accepted (used by the harnesses).
    pub fn tap(&self, to: Option<crossbeam_channel::Sender<(u64, String, Value)>>) {
        *self.tap.lock().unwrap() = to;
    }

    fn write(&self, turn: u64, kind: &str, data: Value) {
        if let Some(t) = self.tap.lock().unwrap().as_ref() {
            let _ = t.send((turn, kind.to_string(), data.clone()));
        }
        let line = json!({"t_ms": (self.t0.elapsed().as_secs_f64() * 1e4).round() / 10.0, "turn": turn, "event": kind, "data": data});
        if let Some((path, f)) = self.log.lock().unwrap().as_mut() {
            if f.metadata().is_ok_and(|m| m.len() > LOG_CAP) {
                if let Ok(fresh) = open_log(path) {
                    *f = fresh;
                }
            }
            let _ = writeln!(f, "{line}");
        }
        if self.verbose {
            eprintln!("{line}");
        }
    }

    fn now_ms(&self) -> u64 {
        self.t0.elapsed().as_millis() as u64
    }

    pub fn phase(&self) -> Phase {
        self.phases.lock().unwrap().phase
    }

    pub fn rejected_transitions(&self) -> usize {
        self.phases.lock().unwrap().rejected()
    }

    /// Move to `to` if that is a legal step; staying where it already is is not a transition. An illegal step changes
    /// nothing and is logged, so a wiring mistake shows up in the session log instead of corrupting the state.
    pub fn enter(&self, to: Phase) -> bool {
        let mut m = self.phases.lock().unwrap();
        if m.phase == to {
            return true;
        }
        let from = m.phase;
        let ok = m.go(to, self.now_ms());
        drop(m);
        self.write(0, if ok { "phase_change" } else { "phase_rejected" }, json!({"from": format!("{from:?}"), "to": format!("{to:?}")}));
        ok
    }

    /// The utterance was accepted as a request: listening, endpointing, thinking, whichever of those steps are still owed.
    pub fn utterance_accepted(&self) {
        if self.phase() == Phase::Idle {
            self.enter(Phase::Listening);
        }
        if self.phase() == Phase::Listening {
            self.enter(Phase::Endpointing);
        }
        self.enter(Phase::Thinking);
    }

    /// A barge-in or "stop": whatever was thinking or speaking is interrupted, then listening resumes.
    pub fn interrupted(&self) {
        if matches!(self.phase(), Phase::Thinking | Phase::Speaking) {
            self.enter(Phase::Interrupted);
        }
        if self.phase() == Phase::Interrupted {
            self.enter(Phase::Listening);
        }
    }

    /// A bounded stamp for a stage; the first one of a stage wins. Stages up to the endpoint belong to the utterance
    /// being heard, the rest to the running turn.
    pub fn stamp(&self, stage: Stage) {
        self.stamp_ms(stage, self.now_ms());
    }

    /// As `stamp`, for a moment that was measured elsewhere (the instant an utterance's audio ended).
    pub fn stamp_at(&self, stage: Stage, at: Instant) {
        self.stamp_ms(stage, at.saturating_duration_since(self.t0).as_millis() as u64);
    }

    fn stamp_ms(&self, stage: Stage, at: u64) {
        let mut t = self.timing.lock().unwrap();
        if stage == Stage::SpeechStart {
            t.0 = Some(TurnTiming::from_stamps(at));
            return;
        }
        let into = |x: &mut TurnTiming| {
            let rel = x.rel(at);
            let slot = match stage {
                Stage::SpeechEnd => &mut x.speech_end,
                Stage::EndpointDecided => &mut x.endpoint_decided,
                Stage::AsrFinal => &mut x.asr_final,
                Stage::Intent => &mut x.intent,
                Stage::FirstToken => &mut x.first_token,
                Stage::TtsFirstAudio => &mut x.tts_first_audio,
                Stage::SpeechStart => return,
            };
            if slot.is_none() {
                *slot = rel;
            }
        };
        match stage {
            Stage::SpeechEnd | Stage::EndpointDecided => t.0.as_mut().map(into),
            _ => t.1.as_mut().map(|(_, x)| into(x)),
        };
    }

    /// Speech began: the machine is endpointing, unless a reply is still playing (whether that is a barge-in is not yet known).
    pub fn speech_started(&self) {
        self.stamp(Stage::SpeechStart);
        if self.phase() == Phase::Idle {
            self.enter(Phase::Listening);
        }
        if matches!(self.phase(), Phase::Listening | Phase::Interrupted) {
            self.enter(Phase::Endpointing);
        }
    }

    /// The sound ended without becoming an utterance (a click, a cough): back to listening.
    pub fn speech_dropped(&self) {
        if self.phase() == Phase::Endpointing {
            self.enter(Phase::Listening);
        }
    }

    /// A turn has begun: it takes over the stamps of the utterance it came from.
    pub fn begin_turn(&self, turn: u64) {
        let mut t = self.timing.lock().unwrap();
        let heard = t.0.take().unwrap_or_else(|| TurnTiming::from_stamps(self.now_ms()));
        t.1 = Some((turn, heard));
    }

    /// A turn is over: the phase returns to listening if nothing interrupted it, and its timing record is logged.
    pub fn finish_turn(&self, turn: &Turn) -> Option<Value> {
        if turn.cancel.is_cancelled() {
            self.interrupted();
        } else if matches!(self.phase(), Phase::Thinking | Phase::Speaking) {
            self.enter(Phase::Listening);
        }
        let record = {
            let mut t = self.timing.lock().unwrap();
            match t.1.take() {
                Some((id, x)) if id == turn.id => Some(x.record(id)),
                other => {
                    t.1 = other;
                    None
                }
            }
        };
        if let Some(r) = &record {
            self.write(turn.id, "turn_timing", r.clone());
        }
        record
    }

    /// Session-level or lifecycle event.
    pub fn emit(&self, turn: u64, kind: &str, data: Value) {
        self.write(turn, kind, data);
    }

    /// Output of a turn (transcript, token, audio). Returns false, and drops it, if the turn is no longer current.
    pub fn content(&self, turn: &Turn, kind: &str, data: Value) -> bool {
        if turn.cancel.is_cancelled() || self.current.load(Ordering::SeqCst) != turn.id {
            self.stale_rejected.fetch_add(1, Ordering::SeqCst);
            return false;
        }
        self.write(turn.id, kind, data);
        true
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn content_from_an_old_or_cancelled_turn_is_rejected() {
        let ev = Events::new(None, false).unwrap();
        let a = ev.new_turn();
        assert!(ev.content(&a, "token", json!("x")));
        let b = ev.new_turn();
        assert!(!ev.content(&a, "token", json!("late")));
        ev.cancel_turn(&b);
        assert!(!ev.content(&b, "audio", json!(1)));
        assert_eq!(ev.stale_rejected.load(Ordering::SeqCst), 2);
    }

    #[test]
    fn a_turn_walks_the_legal_phases_and_leaves_a_timing_record() {
        let ev = Events::new(None, false).unwrap();
        ev.enter(Phase::Listening);
        ev.stamp(Stage::SpeechStart);
        ev.enter(Phase::Endpointing);
        ev.stamp(Stage::SpeechEnd);
        ev.stamp(Stage::EndpointDecided);
        let t = ev.new_turn();
        ev.utterance_accepted();
        ev.begin_turn(t.id);
        ev.stamp(Stage::AsrFinal);
        ev.stamp(Stage::Intent);
        ev.stamp(Stage::FirstToken);
        assert!(ev.enter(Phase::Speaking));
        ev.stamp(Stage::TtsFirstAudio);
        let r = ev.finish_turn(&t).expect("a record");
        assert_eq!(ev.phase(), Phase::Listening);
        assert_eq!(ev.rejected_transitions(), 0);
        assert!(r["stages_ms"]["response_latency"].is_number(), "{r}");
        assert!(r["stamps_ms"]["asr_final"].is_number());
    }

    #[test]
    fn an_interruption_is_legal_from_thinking_and_speaking_and_never_negative_in_time() {
        let ev = Events::new(None, false).unwrap();
        let t = ev.new_turn();
        ev.utterance_accepted(); // idle: the owed listening and endpointing steps are taken first
        ev.begin_turn(t.id);
        assert_eq!(ev.phase(), Phase::Thinking);
        ev.cancel_turn(&t);
        ev.interrupted();
        assert_eq!(ev.phase(), Phase::Listening);
        let r = ev.finish_turn(&t).unwrap();
        assert!(r["stages_ms"]["response_latency"].is_null(), "a stage that never happened is null: {r}");
        assert_eq!(ev.rejected_transitions(), 0);
        // An illegal step changes nothing and is counted.
        assert!(!ev.enter(Phase::Speaking));
        assert_eq!((ev.phase(), ev.rejected_transitions()), (Phase::Listening, 1));
    }

    #[test]
    fn cancel_unblocks_a_pending_read() {
        let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let port = l.local_addr().unwrap().port();
        let ev = Events::new(None, false).unwrap();
        let t = ev.new_turn();
        let t2 = t.clone();
        let h = std::thread::spawn(move || crate::http::request(port, "GET", "/", "text/plain", b"", Some(&t2.cancel)).is_err());
        let _held = l.accept().unwrap();
        std::thread::sleep(std::time::Duration::from_millis(50));
        let at = Instant::now();
        ev.cancel_turn(&t);
        assert!(h.join().unwrap());
        assert!(at.elapsed().as_millis() < 200);
    }
}

#[cfg(test)]
mod log_tests {
    use std::os::unix::fs::PermissionsExt;

    #[test]
    fn the_previous_session_is_kept_once_and_both_are_private() {
        let dir = std::env::temp_dir().join(format!("voice-log-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let log = dir.join("v.jsonl");
        std::fs::write(&log, "first session\n").unwrap();
        super::open_log(&log).unwrap();
        assert_eq!(std::fs::read_to_string(dir.join("v.jsonl.1")).unwrap(), "first session\n");
        assert_eq!(std::fs::read_to_string(&log).unwrap(), "");
        assert_eq!(std::fs::metadata(&log).unwrap().permissions().mode() & 0o777, 0o600);
        super::open_log(&log).unwrap();
        assert_eq!(std::fs::read_to_string(dir.join("v.jsonl.1")).unwrap(), "first session\n", "an empty session replaces nothing");
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
