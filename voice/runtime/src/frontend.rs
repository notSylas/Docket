//! Mic chunks -> 16 kHz -> optional echo cancellation -> 32 ms frames with a speech probability.
use std::collections::VecDeque;
use std::time::{Duration, Instant};

use crate::aec::{Aec, EchoHealth, FRAME};
use crate::audio::To16k;
use crate::echo_ref::EchoRef;
use crate::vad::{Edge, Endpointer, Silero, WINDOW};

pub struct Frame {
    pub pcm: Vec<f32>,
    pub prob: f32,
    pub captured: Instant,
    /// The same 32 ms with our own playback cancelled out, for the interrupt spotter only. Empty when not produced.
    pub spot: Vec<f32>,
    /// A second canceller's reading of the same audio (they fail at different times). Empty when not produced.
    pub spot2: Vec<f32>,
    /// False while a canceller is failing: nothing may then be taken as someone talking over our own voice.
    pub echo_ok: bool,
}

pub struct FrontEnd {
    mic_rate: u32,
    mic_rs: To16k,
    ref_rs: To16k,
    mic: Vec<f32>,
    far: EchoRef,
    out: Vec<f32>,
    aec: Aec,
    delay_ms: i32,
    vad: Silero,
    /// A second canceller whose output is used only to hear "stop" or the wake name over a reply; recognition of ordinary
    /// requests keeps the untouched signal.
    spotter: Option<Aec>,
    spot_out: Vec<f32>,
    second: Option<Aec>,
    second_out: Vec<f32>,
    health: EchoHealth,
    /// DOCKET_VOICE_AEC_DUMP=DIR (diagnosis only): microphone, reference and cancelled signal as raw 16 kHz mono s16le.
    dump: Option<[std::fs::File; 3]>,
}

impl FrontEnd {
    pub fn new(mic_rate: u32, ref_rate: u32, aec: Aec, delay_ms: i32, vad: Silero) -> Self {
        FrontEnd { mic_rate, mic_rs: To16k::new(mic_rate), ref_rs: To16k::new(ref_rate), mic: vec![], far: EchoRef::default(), out: vec![], aec,
                   delay_ms, vad, spotter: None, spot_out: vec![], second: None, second_out: vec![], health: EchoHealth::default(),
                   dump: std::env::var_os("DOCKET_VOICE_AEC_DUMP").and_then(|d| {
                       let open = |n: &str| std::fs::File::create(std::path::Path::new(&d).join(n)).ok();
                       Some([open("near.raw")?, open("far.raw")?, open("spot.raw")?])
                   }) }
    }

    pub fn spot_with(&mut self, aec: Aec, second: Aec) {
        self.spotter = Some(aec);
        self.second = Some(second);
    }

    pub fn reset_vad(&mut self) {
        self.vad.reset();
    }

    pub fn into_vad(self) -> Silero {
        self.vad
    }

    pub fn reference(&mut self, played: &[f32]) {
        let mut x = Vec::new();
        self.ref_rs.push(played, &mut x);
        self.far.push(&x);
    }

    pub fn push(&mut self, chunk: &[f32], captured: Instant) -> anyhow::Result<Vec<Frame>> {
        self.mic_rs.push(chunk, &mut self.mic);
        while self.mic.len() >= FRAME {
            let near: Vec<f32> = self.mic.drain(..FRAME).collect();
            let far = self.far.take(&near);
            if let Some(s) = self.spotter.as_mut() {
                let echoless = s.cancel(&near, &far, self.delay_ms);
                self.health.note(echoless.is_some(), captured);
                let echoless = echoless.unwrap_or_else(|| near.clone());
                if let Some(d) = self.dump.as_mut() {
                    for (a, b) in [(&near[..], 0), (&far[..], 1), (&echoless[..], 2)] {
                        let bytes: Vec<u8> = a.iter().flat_map(|x| ((x.clamp(-1.0, 1.0) * 32767.0) as i16).to_le_bytes()).collect();
                        let _ = std::io::Write::write_all(&mut d[b], &bytes);
                    }
                }
                self.spot_out.extend(echoless);
            }
            if let Some(s) = self.second.as_mut() {
                let echoless = s.cancel(&near, &far, self.delay_ms);
                self.health.note(echoless.is_some(), captured);
                self.second_out.extend(echoless.unwrap_or_else(|| near.clone()));
            }
            let cleaned = self.aec.cancel(&near, &far, self.delay_ms);
            self.health.note(cleaned.is_some(), captured);
            self.out.extend(cleaned.unwrap_or(near));
        }
        let mut frames = Vec::new();
        let end = captured + Duration::from_secs_f64(chunk.len() as f64 / self.mic_rate as f64);
        while self.out.len() >= WINDOW {
            let pcm: Vec<f32> = self.out.drain(..WINDOW).collect();
            let at = frame_time(end, self.out.len());
            let prob = self.vad.prob(&pcm)?;
            let spot = if self.spot_out.len() >= WINDOW { self.spot_out.drain(..WINDOW).collect() } else { vec![] };
            let spot2 = if self.second_out.len() >= WINDOW { self.second_out.drain(..WINDOW).collect() } else { vec![] };
            frames.push(Frame { pcm, prob, captured: at, spot, spot2, echo_ok: self.health.ok(captured) });
        }
        Ok(frames)
    }
}

/// When a frame's audio ended: the end of the chunk that completed it, less the audio still waiting after it.
fn frame_time(chunk_end: Instant, samples_after: usize) -> Instant {
    chunk_end.checked_sub(Duration::from_secs_f64(samples_after as f64 / 16000.0)).unwrap_or(chunk_end)
}

const PREROLL: usize = 10; // 320 ms kept from before the detected onset
const MAX_UTTERANCE: usize = 16000 * 30;

/// Collects one utterance. With `keep_all` (push-to-talk) everything is kept from the start.
/// What the microphone delivered while listening.
#[derive(Default, Clone, Copy)]
pub struct Levels {
    pub peak: f32,
    pub loudest_dbfs: f64, // loudest 32 ms frame
    pub best_prob: f32,
    pub clipped: u32,
    pub frames: u32,
    /// Handed over at the length limit while the person was still speaking.
    pub truncated: bool,
}

impl Levels {
    pub fn add(&mut self, f: &Frame) {
        let db = crate::dsp::dbfs(&f.pcm);
        self.loudest_dbfs = if self.frames == 0 { db } else { self.loudest_dbfs.max(db) };
        self.frames += 1;
        self.best_prob = self.best_prob.max(f.prob);
        for v in &f.pcm {
            self.peak = self.peak.max(v.abs());
            self.clipped += (v.abs() >= 0.999) as u32;
        }
    }
    pub fn json(&self) -> serde_json::Value {
        serde_json::json!({"loudest_dbfs": (self.loudest_dbfs * 10.0).round() / 10.0, "peak": self.peak, "best_speech_score": self.best_prob,
                           "clipped_samples": self.clipped, "listened_s": self.frames as f64 * WINDOW as f64 / 16000.0})
    }
    pub fn explain(&self) -> String {
        let why = if self.frames == 0 { "no audio arrived from the microphone" }
            else if self.peak < 1e-4 { "the microphone delivered silence: muted, or the wrong device" }
            else if self.loudest_dbfs < -48.0 { "the input is very quiet: move closer or choose another microphone" }
            else { "sound arrived but it did not look like speech" };
        format!("{why} (loudest {:.0} dBFS, speech score {:.2})", self.loudest_dbfs, self.best_prob)
    }
}

pub struct Listener {
    pub levels: Levels,
    pub end: Endpointer,
    keep_all: bool,
    preroll: VecDeque<Vec<f32>>,
    buf: Vec<f32>,
    last_voiced: Option<Instant>,
    /// Voiced frames of the utterance in progress (the onset frames included); short bursts are not speech.
    voiced: u32,
    /// Held to talk: speech has begun, so the quiet before it has been trimmed.
    begun: bool,
    /// The last utterance was handed over because it reached the length limit, not because the speaker stopped.
    pub truncated: bool,
}

pub enum Heard {
    Nothing,
    Started,
    Utterance(Vec<f32>, Instant),
}

impl Listener {
    pub fn new(end: Endpointer, keep_all: bool) -> Self {
        Listener { levels: Levels::default(), end, keep_all, preroll: VecDeque::new(), buf: vec![], last_voiced: None, voiced: 0, begun: false, truncated: false }
    }

    pub fn push(&mut self, f: Frame) -> Heard {
        self.levels.add(&f);
        if f.prob >= self.end.cfg.end_prob {
            self.last_voiced = Some(f.captured);
        }
        let was_speaking = self.end.speaking;
        let edge = self.end.push(f.prob);
        if was_speaking && f.prob >= self.end.cfg.end_prob {
            self.voiced += 1;
        }
        if self.keep_all || self.end.speaking || edge == Some(Edge::End) {
            self.buf.extend(&f.pcm);
        } else {
            self.preroll.push_back(f.pcm);
            if self.preroll.len() > PREROLL {
                self.preroll.pop_front();
            }
        }
        match edge {
            Some(Edge::Start) => {
                self.voiced = self.end.cfg.start_frames;
                if !self.keep_all {
                    self.buf = self.preroll.drain(..).flatten().chain(std::mem::take(&mut self.buf)).collect();
                } else if !std::mem::replace(&mut self.begun, true) {
                    // The length limit counts from here, not from when the button was pressed: keep a second of what came before.
                    let lead = self.buf.len().saturating_sub(16000);
                    self.buf.drain(..lead);
                }
                Heard::Started
            }
            Some(Edge::End) if !self.keep_all && crate::turn_policy::is_noise_burst(self.voiced) => {
                self.buf.clear();
                self.last_voiced = None;
                self.voiced = 0;
                Heard::Nothing
            }
            // Held to talk, a click is not a request: keep listening.
            Some(Edge::End) if crate::turn_policy::is_noise_burst(self.voiced) => {
                self.voiced = 0;
                self.last_voiced = None;
                Heard::Nothing
            }
            Some(Edge::End) => self.take().map(|(a, t)| Heard::Utterance(a, t)).unwrap_or(Heard::Nothing),
            None if self.buf.len() >= MAX_UTTERANCE => {
                (self.truncated, self.levels.truncated) = (true, true);
                self.take().map(|(a, t)| Heard::Utterance(a, t)).unwrap_or(Heard::Nothing)
            }
            None => Heard::Nothing,
        }
    }

    /// Close to the length limit while still speaking.
    pub fn nearly_full(&self) -> bool {
        self.end.speaking && self.buf.len() >= MAX_UTTERANCE - 16000 * 5
    }

    /// Everything collected, whether or not the detector ever counted it as speech (a very quiet voice).
    pub fn take_anyway(&mut self) -> Option<(Vec<f32>, Instant)> {
        self.last_voiced = None;
        self.end.speaking = false;
        let audio = std::mem::take(&mut self.buf);
        (!audio.is_empty()).then(|| (audio, Instant::now()))
    }

    /// The most recent audio of the utterance being spoken (at most `max` samples) and how many samples it holds in all.
    pub fn snapshot(&self, max: usize) -> (Vec<f32>, usize) {
        let n = self.buf.len();
        (self.buf[n.saturating_sub(max)..].to_vec(), n)
    }

    /// Starts with audio already heard (the words that interrupted a reply), as an utterance in progress.
    pub fn continue_from(&mut self, audio: Vec<f32>, now: Instant) {
        self.buf = audio;
        self.end.speaking = true;
        self.voiced = crate::turn_policy::MIN_VOICED_FRAMES; // it already held speech
        self.last_voiced = Some(now);
    }

    /// Drops all but the last `keep` samples of the utterance being collected: what came before was only our own voice.
    pub fn forget_before(&mut self, keep: usize) {
        let drop = self.buf.len().saturating_sub(keep);
        self.buf.drain(..drop);
    }

    /// Hand over what was collected (push-to-talk release). None if no speech was detected in it.
    pub fn take(&mut self) -> Option<(Vec<f32>, Instant)> {
        // Nothing is taken when the detector counted no speech: `take_anyway` can still have it.
        let at = self.last_voiced.take()?;
        let audio = std::mem::take(&mut self.buf);
        self.end.speaking = false;
        (!audio.is_empty()).then_some((audio, at))
    }
}

#[cfg(test)]
mod listener_tests {
    use super::*;
    use crate::vad::EndpointCfg;

    fn feed(l: &mut Listener, prob: f32, n: usize) -> Vec<&'static str> {
        (0..n).map(|_| match l.push(Frame { pcm: vec![0.1; WINDOW], prob, captured: Instant::now(), spot: vec![], spot2: vec![], echo_ok: true }) {
            Heard::Nothing => "nothing", Heard::Started => "started", Heard::Utterance(..) => "utterance" }).collect()
    }

    #[test]
    fn a_push_to_talk_pause_hands_over_the_speech_once() {
        let mut l = Listener::new(Endpointer::new(EndpointCfg { end_frames: 8, ..EndpointCfg::LISTEN }), true);
        assert!(!feed(&mut l, 0.9, 30).contains(&"utterance"));
        assert_eq!(feed(&mut l, 0.0, 20).iter().filter(|h| **h == "utterance").count(), 1);
        assert!(l.take().is_none()); // nothing is left to be sent twice
    }

    #[test]
    fn the_length_limit_counts_from_speech_not_from_the_press() {
        let mut l = Listener::new(Endpointer::new(EndpointCfg::LISTEN), true);
        feed(&mut l, 0.0, 250); // eight seconds of thinking before speaking
        feed(&mut l, 0.9, 10);
        assert!(l.snapshot(usize::MAX).1 < 16000 * 2);
        let out = feed(&mut l, 0.9, 1000);
        assert_eq!(out.iter().filter(|h| **h == "utterance").count(), 1);
        assert!(l.truncated);
    }

    #[test]
    fn a_short_burst_is_rejected_and_real_speech_is_kept_with_preroll() {
        let mut l = Listener::new(Endpointer::new(EndpointCfg::LISTEN), false);
        feed(&mut l, 0.0, 12);
        // 2 onset frames, one more voiced, then silence: 3 voiced frames (~96 ms) is a click, not speech.
        let mut out = feed(&mut l, 0.9, 3);
        out.extend(feed(&mut l, 0.0, 22));
        assert!(out.contains(&"started") && !out.contains(&"utterance"), "{out:?}");
        assert!(l.take().is_none());
        // 30 voiced frames (~1 s) then silence is an utterance holding the pre-roll too.
        let mut out = feed(&mut l, 0.0, 12);
        out.extend(feed(&mut l, 0.9, 30));
        out.extend(feed(&mut l, 0.0, 22));
        assert_eq!(out.iter().filter(|x| **x == "utterance").count(), 1, "{out:?}");
    }

    #[test]
    fn a_shortened_silence_ends_the_utterance_sooner() {
        let mut l = Listener::new(Endpointer::new(EndpointCfg::LISTEN), false);
        feed(&mut l, 0.9, 20);
        l.end.cfg.end_frames = crate::turn_policy::adaptive_end_frames(22, "what is the notice period in the contract?");
        let out = feed(&mut l, 0.0, 14);
        assert_eq!(out.last(), Some(&"utterance"), "{out:?}");
    }
}

#[cfg(test)]
mod timing_tests {
    use super::*;

    #[test]
    fn frames_of_one_chunk_have_their_own_times() {
        let end = Instant::now() + Duration::from_secs(10);
        assert_eq!(frame_time(end, 0), end);
        assert_eq!(end - frame_time(end, WINDOW * 2), Duration::from_millis(64));
    }
}
