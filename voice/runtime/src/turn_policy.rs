//! Turn-taking policy that is pure arithmetic over frames, text and timestamps, so it is tested on synthetic traces
//! with no audio device: adaptive end-of-speech silence, noise-burst rejection, the pipeline phase machine and the
//! per-turn latency record.
use std::time::Duration;

use serde_json::{json, Value};

/// Frames are 32 ms (see vad::WINDOW).
pub const FRAME_MS: u32 = 32;
/// Fewest quiet frames that can end an utterance whatever the text says (~448 ms).
pub const MIN_END_FRAMES: u32 = 14;
/// Most quiet frames the policy ever waits (~1.4 s); a held utterance still has the turn-model hold on top.
pub const MAX_END_FRAMES: u32 = 44;
/// Fewest voiced frames (~128 ms) an utterance needs. "stop" is longer than this; a door slam or key click is not.
pub const MIN_VOICED_FRAMES: u32 = 4;

#[derive(Debug, PartialEq, Clone, Copy)]
pub enum Ending {
    /// Nothing recognised yet: keep the configured silence.
    Unknown,
    /// A finished question or statement: the speaker is probably done, answer sooner.
    Complete,
    /// A filler, a trailing conjunction/article or a comma: the speaker is probably thinking, wait longer.
    Hesitant,
}

fn last_word(text: &str) -> String {
    text.trim_end_matches(|c: char| !c.is_alphanumeric() && c != '\'')
        .rsplit(|c: char| !c.is_alphanumeric() && c != '\'')
        .next()
        .unwrap_or("")
        .to_lowercase()
}

/// Reads the provisional transcript of the utterance in progress.
pub fn classify_ending(partial: &str) -> Ending {
    let t = partial.trim();
    if t.is_empty() {
        return Ending::Unknown;
    }
    let tail = t.trim_end_matches(['"', '\'', ')']).trim_end();
    if tail.ends_with([',', ';', ':', '-', '…']) || tail.ends_with("...") {
        return Ending::Hesitant;
    }
    let w = last_word(tail);
    const HESITANT: [&str; 22] = ["um", "uh", "umm", "uhh", "er", "erm", "hmm", "like", "so", "and", "or", "but", "the", "a", "an", "then", "because", "if", "to", "of", "with", "that"];
    if HESITANT.contains(&w.as_str()) {
        return Ending::Hesitant;
    }
    let words = tail.split_whitespace().count();
    if tail.ends_with(['?', '!']) && words >= 3 {
        return Ending::Complete;
    }
    // A full stop is weak evidence (recognisers write one after a cut-off), so it needs a real clause and no cut-off word.
    if tail.ends_with('.') && words >= 4 {
        const CUT_OFF: [&str; 12] = ["in", "on", "at", "for", "from", "by", "is", "was", "are", "were", "what", "which"];
        if !CUT_OFF.contains(&w.as_str()) {
            return Ending::Complete;
        }
    }
    Ending::Unknown
}

/// Quiet frames that end the utterance: `base` scaled by what the partial transcript suggests, clamped.
pub fn adaptive_end_frames(base: u32, partial: &str) -> u32 {
    let scaled = match classify_ending(partial) {
        Ending::Unknown => base,
        Ending::Complete => base * 3 / 5,
        Ending::Hesitant => base * 3 / 2,
    };
    // Never below the floor, never above the ceiling, and never shorter than the configured silence for Unknown.
    scaled.clamp(MIN_END_FRAMES.min(base), MAX_END_FRAMES.max(base))
}

/// An utterance with too little voiced audio is a noise burst, not speech.
pub fn is_noise_burst(voiced_frames: u32) -> bool {
    voiced_frames < MIN_VOICED_FRAMES
}

// ---- end of turn --------------------------------------------------------------------------------------------------
//
// The voice activity detector only proposes an end (a short quiet, the same for everyone). Whether the turn is committed
// then depends on the words so far and on the acoustic turn model; an unfinished sentence is given a bounded extra wait and
// joined with what comes next. A finished one is not made to wait.

/// What the words so far say about the sentence.
#[derive(Debug, PartialEq, Eq, PartialOrd, Ord, Clone, Copy)]
pub enum Wording {
    /// Nothing in the words says it goes on.
    Closed,
    /// A question mark after a preposition: "what is it for?" is finished, "who did we sign with" may not be.
    Trailing,
    /// It may go on: "... April 2" is how "April to" is often written.
    Ambiguous,
    /// No request ends like this ("... in the", "... and", "um").
    Open,
}

pub fn wording(text: &str) -> Wording {
    let t = text.trim().trim_end_matches(['"', '\'', ')']).trim_end();
    if t.is_empty() {
        return Wording::Open;
    }
    let question = t.ends_with('?');
    let lower = t.to_lowercase();
    let words: Vec<&str> = lower.split(|c: char| !c.is_alphanumeric() && c != '\'').filter(|w| !w.is_empty()).collect();
    let Some(&last) = words.last() else { return Wording::Open };
    const FILLERS: [&str; 8] = ["um", "umm", "uh", "uhh", "er", "erm", "hmm", "ah"];
    const NEVER_LAST: [&str; 17] = ["the", "a", "an", "and", "or", "but", "nor", "than", "between", "versus", "my", "our", "your", "their", "every", "if", "because"];
    const CUT_OFF: [&str; 20] = ["of", "to", "in", "on", "at", "for", "from", "with", "by", "is", "was", "are", "were", "what", "which", "that", "as", "about", "into", "then"];
    if t.ends_with([',', '-', ':', ';', '…']) || t.ends_with("...") || FILLERS.contains(&last) || NEVER_LAST.contains(&last) {
        return Wording::Open;
    }
    if !question && CUT_OFF.contains(&last) {
        return Wording::Open;
    }
    const WHEN: [&str; 21] = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december",
                              "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "from", "between"];
    let before = words.len().checked_sub(2).map(|i| words[i]).unwrap_or("");
    if matches!(last, "2" | "two" | "too" | "4") && WHEN.contains(&before) {
        return Wording::Ambiguous;
    }
    // "What is it for?" ends on a preposition; so does "who signed the agreement with". The mark is the recogniser's guess.
    if question && CUT_OFF.contains(&last) {
        return Wording::Trailing;
    }
    Wording::Closed
}

/// The quiet that proposes an end of turn (576 ms).
pub const PROPOSE_END_FRAMES: u32 = 18;
/// No utterance is held open for more when it already holds this much speech.
pub const MAX_UTTERANCE_S: usize = 25;

/// How much longer to wait, after the proposed end, before committing. Zero commits now. `acoustic` is the turn model's
/// probability that the speaker has finished (None when the model is not available).
/// `question`: the recogniser ended the words with a question mark, weak evidence that a whole question was said.
pub fn extra_wait_ms(words: Wording, question: bool, acoustic: Option<f64>) -> u64 {
    match (words, acoustic) {
        (Wording::Open, Some(p)) if p < 0.3 => 3800,
        (Wording::Open, _) => 3200,
        (Wording::Ambiguous, _) => 2200,
        (Wording::Trailing, Some(p)) if p < 0.5 => 2200,
        (Wording::Trailing, _) => 0,
        (Wording::Closed, Some(p)) if p < 0.1 => 2200,
        (Wording::Closed, Some(p)) if p < 0.5 => if question { 1100 } else { 1700 },
        (Wording::Closed, _) => 0,
    }
}

// ---- pipeline phases --------------------------------------------------------------------------------------------

#[derive(Debug, PartialEq, Eq, Clone, Copy)]
pub enum Phase {
    Idle,
    Listening,
    Endpointing,
    Thinking,
    Speaking,
    Interrupted,
}

pub fn legal(from: Phase, to: Phase) -> bool {
    use Phase::*;
    matches!(
        (from, to),
        (Idle, Listening)
            | (Listening, Endpointing)      // speech detected
            | (Listening, Idle)             // muted / standby
            | (Endpointing, Listening)      // noise burst rejected, or the speaker went on
            | (Endpointing, Thinking)       // utterance accepted
            | (Thinking, Speaking)          // first audio
            | (Thinking, Interrupted)       // barge-in or stop before any audio
            | (Thinking, Listening)         // finished with nothing to say (cancelled/superseded)
            | (Speaking, Listening)         // reply finished
            | (Speaking, Interrupted)       // barge-in
            | (Interrupted, Listening)      // cleanup done
            | (Interrupted, Endpointing)    // the interrupting words are the next utterance
    )
}

pub struct PhaseMachine {
    pub phase: Phase,
    /// (ms since start, from, to) of every accepted transition, plus rejected ones with `rejected` set.
    pub trace: Vec<(u64, Phase, Phase, bool)>,
}

impl PhaseMachine {
    pub fn new() -> Self {
        PhaseMachine { phase: Phase::Idle, trace: vec![] }
    }
    /// Returns whether the transition was legal; an illegal one changes nothing and is traced as rejected.
    pub fn go(&mut self, to: Phase, at_ms: u64) -> bool {
        let ok = legal(self.phase, to);
        self.trace.push((at_ms, self.phase, to, !ok));
        if ok {
            self.phase = to;
        }
        ok
    }
    pub fn rejected(&self) -> usize {
        self.trace.iter().filter(|t| t.3).count()
    }
}

impl Default for PhaseMachine {
    fn default() -> Self {
        Self::new()
    }
}

// ---- per-turn latency record ------------------------------------------------------------------------------------

/// Milliseconds since the turn's `speech_start`; `None` for a stage that never happened.
#[derive(Default, Debug, Clone)]
pub struct TurnTiming {
    pub speech_start: u64,
    pub speech_end: Option<u64>,
    pub endpoint_decided: Option<u64>,
    pub asr_final: Option<u64>,
    pub intent: Option<u64>,
    pub first_token: Option<u64>,
    pub tts_first_audio: Option<u64>,
}

fn gap(a: Option<u64>, b: Option<u64>) -> Value {
    match (a, b) {
        (Some(a), Some(b)) if b >= a => json!(b - a),
        _ => Value::Null, // missing or out of order: never a negative or invented duration
    }
}

impl TurnTiming {
    /// All stamps are absolute milliseconds on one clock.
    pub fn from_stamps(speech_start: u64) -> Self {
        TurnTiming { speech_start, ..Default::default() }
    }
    pub fn rel(&self, abs: u64) -> Option<u64> {
        abs.checked_sub(self.speech_start)
    }
    /// The structured record: raw stamps plus the stage durations people care about.
    pub fn record(&self, turn: u64) -> Value {
        json!({
            "turn": turn,
            "stamps_ms": {
                "speech_start": 0, "speech_end": self.speech_end, "endpoint_decided": self.endpoint_decided,
                "asr_final": self.asr_final, "intent": self.intent, "first_token": self.first_token,
                "tts_first_audio": self.tts_first_audio,
            },
            "stages_ms": {
                "utterance": gap(Some(0), self.speech_end),
                "endpoint_wait": gap(self.speech_end, self.endpoint_decided),
                "asr": gap(self.endpoint_decided, self.asr_final),
                "intent": gap(self.asr_final, self.intent),
                "llm_first_token": gap(self.intent, self.first_token),
                // An answer published whole streams no text first: its audio is then timed from the request.
                "tts_first_audio": gap(self.first_token.or(self.intent), self.tts_first_audio),
                // What the speaker experiences: end of speech to the first sound back.
                "response_latency": gap(self.speech_end, self.tts_first_audio),
            },
        })
    }
}

pub fn frames_to_duration(frames: u32) -> Duration {
    Duration::from_millis((frames * FRAME_MS) as u64)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn complete_questions_end_sooner_and_hesitations_later() {
        let base = 22;
        assert_eq!(adaptive_end_frames(base, ""), 22);
        assert_eq!(adaptive_end_frames(base, "what is the notice period in the contract?"), 13u32.max(MIN_END_FRAMES));
        assert!(adaptive_end_frames(base, "what is the notice period in the contract?") < base);
        assert_eq!(adaptive_end_frames(base, "what is the notice period and"), 33);
        assert_eq!(adaptive_end_frames(base, "so I was wondering, um"), 33);
        assert_eq!(adaptive_end_frames(base, "tell me about the invoice,"), 33);
        assert_eq!(adaptive_end_frames(base, "open the file"), 22);
    }

    #[test]
    fn a_full_stop_after_a_cut_off_word_is_not_complete() {
        assert_eq!(classify_ending("what is the total in."), Ending::Unknown);
        assert_eq!(classify_ending("open the invoice from March."), Ending::Complete);
        assert_eq!(classify_ending("yes."), Ending::Unknown); // too short to trust
    }

    #[test]
    fn the_wait_is_always_bounded() {
        for text in ["", "um", "a b c d e?", "x and", "..."] {
            for base in [8u32, 22, 40] {
                let n = adaptive_end_frames(base, text);
                assert!(n >= MIN_END_FRAMES.min(base) && n <= MAX_END_FRAMES.max(base), "{text} {base} {n}");
            }
        }
    }

    #[test]
    fn cut_off_wording_is_open_and_finished_requests_are_not() {
        for open in ["what is the notice period in the?", "compare the expenses for March and", "who signed the agreement with.", "what is the um?",
                     "I want to know the a.", "what was the total revenue for,", "", "show me my"] {
            assert_eq!(wording(open), Wording::Open, "{open}");
        }
        for maybe in ["what was the total revenue for April 2?", "rent from 2"] {
            assert_eq!(wording(maybe), Wording::Ambiguous, "{maybe}");
        }
        assert_eq!(wording("what is it for?"), Wording::Trailing);
        for closed in ["what documents do I have?", "show me the sales report.", "what was the expenditure in March", "what is this?", "how much is item 2?"] {
            assert_eq!(wording(closed), Wording::Closed, "{closed}");
        }
    }

    #[test]
    fn the_extra_wait_is_bounded_and_zero_only_for_a_finished_request() {
        for w in [Wording::Closed, Wording::Ambiguous, Wording::Open, Wording::Trailing] {
            for p in [None, Some(0.0), Some(0.2), Some(0.99)] {
                assert!(extra_wait_ms(w, false, p) <= 3800);
                let finished = matches!(w, Wording::Closed | Wording::Trailing) && p.is_none_or(|p| p >= 0.5);
                assert_eq!(extra_wait_ms(w, true, p) == 0, finished, "{w:?} {p:?}");
            }
        }
    }

    #[test]
    fn short_bursts_are_noise() {
        assert!(is_noise_burst(2));
        assert!(is_noise_burst(3));
        assert!(!is_noise_burst(4));
    }

    #[test]
    fn phases_follow_the_legal_table_and_illegal_moves_change_nothing() {
        let mut m = PhaseMachine::new();
        for (to, ok) in [(Phase::Listening, true), (Phase::Speaking, false), (Phase::Endpointing, true), (Phase::Thinking, true),
                         (Phase::Speaking, true), (Phase::Interrupted, true), (Phase::Endpointing, true), (Phase::Idle, false)] {
            assert_eq!(m.go(to, 0), ok, "{to:?}");
        }
        assert_eq!(m.phase, Phase::Endpointing);
        assert_eq!(m.rejected(), 2);
        assert_eq!(m.trace.len(), 8);
    }

    #[test]
    fn nothing_leaves_idle_except_listening() {
        use Phase::*;
        for to in [Idle, Endpointing, Thinking, Speaking, Interrupted] {
            assert!(!legal(Idle, to));
        }
        assert!(legal(Idle, Listening));
    }

    #[test]
    fn timing_arithmetic() {
        let t = TurnTiming {
            speech_start: 1000,
            speech_end: Some(2500),
            endpoint_decided: Some(2900),
            asr_final: Some(3150),
            intent: Some(3200),
            first_token: Some(3900),
            tts_first_audio: Some(4100),
        };
        let r = t.record(7);
        let s = &r["stages_ms"];
        assert_eq!(s["utterance"], 2500);
        assert_eq!(s["endpoint_wait"], 400);
        assert_eq!(s["asr"], 250);
        assert_eq!(s["intent"], 50);
        assert_eq!(s["llm_first_token"], 700);
        assert_eq!(s["tts_first_audio"], 200);
        assert_eq!(s["response_latency"], 1600);
        assert_eq!(t.rel(3500), Some(2500));
        assert_eq!(t.rel(900), None);
    }

    #[test]
    fn missing_or_reversed_stamps_give_null_not_negative() {
        let t = TurnTiming { speech_end: Some(500), endpoint_decided: Some(400), asr_final: None, ..Default::default() };
        let r = t.record(1);
        assert!(r["stages_ms"]["endpoint_wait"].is_null());
        assert!(r["stages_ms"]["asr"].is_null());
        assert!(r["stages_ms"]["response_latency"].is_null());
        assert_eq!(frames_to_duration(22).as_millis(), 704);
    }
}
