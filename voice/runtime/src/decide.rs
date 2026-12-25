//! Recognition and the turn model, run off the control loop.
//!
//! The loop that answers "stop", the cancel key and mute never waits for a model. It hands the audio to a worker thread and
//! goes on; the worker's reading comes back on a channel and is used only if the job that asked for it is still the current
//! one. Dropping a job cancels its token (which closes its requests), so a late or hung recogniser can neither act on a
//! cancelled utterance nor hold anything up.
use std::sync::Arc;
use std::time::{Duration, Instant};

use crossbeam_channel::Sender;
use serde_json::json;

use crate::pipeline::{self, Core};
use crate::session::Cancel;
use crate::{engines, frontend, is_dismissal, turn_policy, vad, wake};

/// How long a reading may take before it is given up (CPU recognition of the longest utterance takes a few seconds).
pub const DECIDE_DEADLINE: Duration = Duration::from_secs(8);
const SPOT_DEADLINE: Duration = Duration::from_secs(3);

/// "Has the speaker finished?"
pub trait TurnEnd: Send + Sync {
    fn complete(&self, pcm: &[f32], cancel: &Cancel) -> anyhow::Result<f64>;
}

impl TurnEnd for engines::TurnModel {
    fn complete(&self, pcm: &[f32], cancel: &Cancel) -> anyhow::Result<f64> {
        engines::TurnModel::complete(self, pcm, cancel)
    }
}

/// An utterance that has ended and is being decided, with what was true when it ended.
pub struct Utterance {
    /// Earlier audio of the same request that was being held.
    pub before: Vec<f32>,
    pub piece: Vec<f32>,
    pub t: Instant,
    pub levels: frontend::Levels,
    pub awake: bool,
    pub over_reply: bool,
    pub overlapped: bool,
    pub answering: bool,
    pub shown_open: bool,
    pub waiting_reply: bool,
    /// Began within a moment of our own reply ending.
    pub after_reply: bool,
    pub quiet_frames: u32,
    pub names: Vec<String>,
    pub wake_mode: bool,
}

#[derive(Default)]
pub struct Readings {
    /// The second recogniser's words for the last piece alone, where the decision needs them.
    pub said: Option<String>,
    /// Both recognisers' words for the whole request: None when it is committed without being read.
    pub words: Option<(String, String)>,
    pub complete: Option<f64>,
}

pub struct Spot {
    /// The turn that was running when the audio was heard.
    pub turn: Option<u64>,
    pub captured: Instant,
}

pub enum Found {
    Utterance(Readings),
    Spot(Option<(String, wake::Interrupt, Vec<f32>)>),
    Overlap(Option<String>),
    Early(String, f64),
}

pub struct Done {
    id: u64,
    found: Found,
}

pub struct Job<T> {
    id: u64,
    cancel: Arc<Cancel>,
    deadline: Instant,
    pub data: T,
}

pub enum Accepted {
    Utterance(Utterance, Readings),
    Spot(Spot, Option<(String, wake::Interrupt, Vec<f32>)>),
    Overlap(Option<u64>, Option<String>),
    Early(Option<u64>, String, f64),
}

pub struct Jobs {
    tx: Sender<Done>,
    next: u64,
    pub utterance: Option<Job<Utterance>>,
    pub spot: Option<Job<Spot>>,
    pub overlap: Option<Job<Option<u64>>>,
    pub early: Option<Job<Option<u64>>>,
}

fn words(engine: Option<&dyn engines::SttEngine>, pcm: &[f32], cancel: &Cancel) -> Option<String> {
    engine.and_then(|e| e.transcribe(pcm, cancel).ok()).map(|t| t.text)
}

fn give_up<T>(slot: &mut Option<Job<T>>) -> Option<T> {
    slot.take().map(|j| {
        j.cancel.cancel();
        j.data
    })
}

impl Jobs {
    pub fn new(tx: Sender<Done>) -> Self {
        Jobs { tx, next: 0, utterance: None, spot: None, overlap: None, early: None }
    }

    fn start<T>(&mut self, deadline: Duration, data: T, work: impl FnOnce(&Cancel) -> Found + Send + 'static) -> Job<T> {
        self.next += 1;
        let (id, cancel, tx) = (self.next, Arc::new(Cancel::default()), self.tx.clone());
        let token = cancel.clone();
        std::thread::spawn(move || {
            let found = work(&token);
            let _ = tx.send(Done { id, found });
        });
        Job { id, cancel, deadline: Instant::now() + deadline, data }
    }

    pub fn decide(&mut self, core: &Arc<Core>, turns: Option<Arc<dyn TurnEnd>>, u: Utterance) {
        give_up(&mut self.utterance);
        let core = core.clone();
        let (piece, before, names) = (u.piece.clone(), u.before.clone(), u.names.clone());
        let (awake, over, answering, waiting, wake_mode) = (u.awake, u.over_reply, u.answering, u.waiting_reply, u.wake_mode);
        let quiet = u.quiet_frames as usize * vad::WINDOW;
        let job = self.start(DECIDE_DEADLINE, u, move |cancel| {
            let checker = core.checker.as_deref();
            let mut out = Readings::default();
            if !awake || over {
                out.said = Some(words(checker, &piece, cancel).unwrap_or_default());
            }
            if !awake {
                // Speech that is not for us goes no further than the second recogniser.
                let said = out.said.as_deref().unwrap_or("");
                let ours = is_dismissal(said, &core.spot_names)
                    || wake::parse(said, &names).is_some_and(|w| is_dismissal(&w.command, &core.spot_names))
                    || (answering && (pipeline::spoken_choice(said).is_some() || pipeline::is_acceptance(said)))
                    || (wake_mode && wake::wake(said, &names).is_some());
                if !ours {
                    return Found::Utterance(out);
                }
            }
            let mut a = before;
            a.extend(piece);
            if waiting || a.len() >= 16000 * turn_policy::MAX_UTTERANCE_S {
                return Found::Utterance(out);
            }
            // Both recognisers, side by side: they drop or rewrite different last words ("in", "and", "to"), and either one
            // hearing an unfinished sentence is enough to wait.
            // The same model twice (no free GPU) is asked once: it cannot disagree with itself.
            let (first, other) = if pipeline::same_recogniser(&core) {
                let only = words(checker, &a, cancel).unwrap_or_default();
                (only.clone(), only)
            } else { std::thread::scope(|scope| {
                let other = scope.spawn(|| words(Some(core.stt.as_ref()), &a, cancel).unwrap_or_default());
                let first = words(checker, &a, cancel);
                let other = other.join().unwrap_or_default();
                match first {
                    Some(w) => (w, other),
                    None => (other, String::new()),
                }
            }) };
            out.words = Some((first, other));
            out.complete = turns.and_then(|m| {
                m.complete(&a[..a.len().saturating_sub(quiet)], cancel).map_err(|e| eprintln!("turn model: {e}")).ok()
            });
            Found::Utterance(out)
        });
        self.utterance = Some(job);
    }

    /// Look for "stop" or the wake name in what is heard over a reply.
    pub fn spot(&mut self, core: &Arc<Core>, names: &[String], windows: [Vec<f32>; 2], turn: Option<u64>, captured: Instant, ended: bool) {
        let (core, names) = (core.clone(), names.to_vec());
        let job = self.start(SPOT_DEADLINE, Spot { turn, captured }, move |cancel| {
            for window in windows {
                if window.is_empty() || crate::dsp::dbfs(&window) <= -48.0 || cancel.is_cancelled() {
                    continue;
                }
                let text = words(core.checker.as_deref(), &window, cancel).unwrap_or_default();
                if std::env::var_os("DOCKET_VOICE_DEBUG").is_some() {
                    core.events.emit(0, "spot", json!({"text": text, "dbfs": crate::dsp::dbfs(&window), "ended": ended}));
                }
                if let Some(kind) = wake::interruption(&text, &names, core.voiced.lock().unwrap().iter()) {
                    return Found::Spot(Some((text, kind, window)));
                }
            }
            Found::Spot(None)
        });
        self.spot = Some(job);
    }

    /// What is being said over a running reply (talk-over mode).
    pub fn overlap(&mut self, core: &Arc<Core>, pcm: Vec<f32>, turn: Option<u64>) {
        let core = core.clone();
        let job = self.start(SPOT_DEADLINE, turn, move |cancel| Found::Overlap(words(core.checker.as_deref(), &pcm, cancel)));
        self.overlap = Some(job);
    }

    /// A short sound while a request is being worked out: is it a bare "stop"?
    pub fn early(&mut self, core: &Arc<Core>, pcm: Vec<f32>, turn: Option<u64>) {
        let core = core.clone();
        let job = self.start(SPOT_DEADLINE, turn, move |cancel| {
            let started = Instant::now();
            let said = words(core.checker.as_deref(), &pcm, cancel).unwrap_or_default();
            Found::Early(said, started.elapsed().as_secs_f64() * 1e3)
        });
        self.early = Some(job);
    }

    /// The reading, if the job that asked for it is still wanted; anything else is late and ignored.
    pub fn accept(&mut self, done: Done) -> Option<Accepted> {
        let id = done.id;
        match done.found {
            Found::Utterance(r) => self.utterance.take_if(|j| j.id == id).map(|j| Accepted::Utterance(j.data, r)),
            Found::Spot(f) => self.spot.take_if(|j| j.id == id).map(|j| Accepted::Spot(j.data, f)),
            Found::Overlap(said) => self.overlap.take_if(|j| j.id == id).map(|j| Accepted::Overlap(j.data, said)),
            Found::Early(said, ms) => self.early.take_if(|j| j.id == id).map(|j| Accepted::Early(j.data, said, ms)),
        }
    }

    /// Take the utterance being decided back (more was said): its requests are closed.
    pub fn take_utterance(&mut self) -> Option<Utterance> {
        give_up(&mut self.utterance)
    }

    pub fn drop_all(&mut self) {
        give_up(&mut self.utterance);
        give_up(&mut self.spot);
        give_up(&mut self.overlap);
        give_up(&mut self.early);
    }

    /// Give up what has taken too long. True when an utterance was among it.
    pub fn expired(&mut self, now: Instant) -> bool {
        if self.spot.as_ref().is_some_and(|j| now >= j.deadline) {
            give_up(&mut self.spot);
        }
        if self.overlap.as_ref().is_some_and(|j| now >= j.deadline) {
            give_up(&mut self.overlap);
        }
        if self.early.as_ref().is_some_and(|j| now >= j.deadline) {
            give_up(&mut self.early);
        }
        if self.utterance.as_ref().is_some_and(|j| now >= j.deadline) {
            give_up(&mut self.utterance);
            return true;
        }
        false
    }
}
