//! One conversational turn: audio/text -> transcript -> streamed answer -> sentence-wise speech.
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Instant;

use crossbeam_channel::bounded;
use serde_json::{json, Value};

use crate::audio::{DeviceStats, Player};
use crate::chunker::Chunker;
use crate::dsp::Resampler;
use crate::engines::{Answerer, Outcome, Progress, SttEngine, Transcript, TtsEngine};
use crate::session::{Events, Stage, Turn};
use crate::speech_plan::{self, announcement};
use crate::wording;

pub struct Core {
    pub root: PathBuf,
    pub events: Arc<Events>,
    pub player: Arc<Player>,
    pub stats: Arc<DeviceStats>,
    pub stt: Box<dyn SttEngine>,
    /// A second, different recognizer whose disagreement on a material item triggers a question.
    pub checker: Option<Box<dyn SttEngine>>,
    pub tts: Box<dyn TtsEngine>,
    pub brain: Box<dyn Answerer>,
    pub history: Mutex<Vec<(String, String)>>,
    pub confirm: Confirm,
    /// A transcript waiting for the user to say or type which reading is right.
    pub awaiting: Mutex<Option<Pending>>,
    /// Set when a sentence that sounded unfinished is sent anyway: it must be confirmed, not answered.
    pub unfinished: AtomicBool,
    /// Consecutive questions asked back without a request being sent: a conversation must not loop on them.
    pub confirm_rounds: std::sync::atomic::AtomicU32,
    /// Set by a "go to sleep" reply: hands-free listening returns to waiting for the wake phrase.
    pub sleep: AtomicBool,
    /// Name shown before replies.
    /// The sources named in the previous spoken answer: a source is spoken only when it changes or is asked for.
    pub last_sources: Mutex<Vec<String>>,
    /// off | low | balanced | high: how much KIVON may volunteer (wording::suggest). Offers only; nothing runs unless the user says yes.
    pub proactivity: String,
    /// The explicit question behind the last offer, and the offers already made.
    pub offer: Mutex<Option<String>>,
    pub offered: Mutex<Vec<String>>,
    /// The last verified, non-abstained answer: "say that again" re-speaks it without asking the engine anything.
    pub last_result: Mutex<Option<(docket_proto::api::AskResult, String)>>,
    /// The last few things put through the loudspeaker, so that our own voice coming back is not taken for a request.
    pub voiced: Mutex<std::collections::VecDeque<String>>,
    pub assistant: String,
    /// Empty unless a wake phrase is in use.
    pub wake_names: Vec<String>,
    /// Names that interrupt a reply, whether or not standby waits for them.
    pub spot_names: Vec<String>,
    /// The person is in the middle of saying something. Nothing new starts playing over them: half-duplex listening
    /// would otherwise discard what they had said so far.
    pub hearing: AtomicBool,
    /// Set when the wake name cut into a reply: the next recording begins with the tail of that reply, up to the name.
    pub named_interrupt: AtomicBool,
    /// The request being turned into words was asked for with a press: if nothing comes of it, say so.
    pub pressed: AtomicBool,
    /// The detector never counted it as speech: whatever is recognised is asked about, never sent as it is.
    pub doubtful: AtomicBool,
    /// A "stop listening" request: the microphone is turned off once the reply has been said.
    pub deafen: AtomicBool,
    /// The recording about to be recognised was cut off at the length limit: it is confirmed, not sent as it is.
    pub cut_off: AtomicBool,
    /// The listening mode is push-to-talk (kept up to date by the control loop).
    pub push_to_talk: AtomicBool,
    /// The last reply asked the person something.
    pub clarifying: AtomicBool,
    /// Only the chime is playing: no echo tail to wait out afterwards.
    pub chiming: AtomicBool,
    /// Off: nothing is read aloud; answers are on screen only.
    pub speak_replies: AtomicBool,
    /// Batch runs do not wait for the loudspeaker.
    pub wait_playback: bool,
    /// When set, the synthesized audio (at the engine's rate) is collected for checking.
    pub capture: Option<Mutex<Vec<f32>>>,
}

#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Confirm {
    Risky,
    Always,
    /// The measurement harnesses only.
    Never,
}

pub struct Pending {
    pub original: String,
    pub proposed: String,
    /// The second recognizer's reading, when it differs materially.
    pub alternative: Option<String>,
    /// Replies that did not choose anything.
    pub strikes: u8,
    /// What the recogniser delivered, sent with whichever reading is chosen.
    pub heard: Value,
    /// When it was asked, and what it would have been asked about.
    pub at: Instant,
    pub context: String,
}

/// How long "which did you mean?" stays open.
const PENDING_FOR: std::time::Duration = std::time::Duration::from_secs(60);

impl Pending {
    pub fn current(&self, core: &Core) -> bool {
        self.at.elapsed() < PENDING_FOR && self.context == core.brain.context_stamp()
    }
}

pub enum Input {
    /// 16 kHz utterance and the instant its audio ended (for end-to-end latency).
    Audio(Vec<f32>, Instant),
    Text(String),
    /// A reading the person has just chosen, with what the recogniser delivered for it.
    Confirmed(String, Value),
    /// A fixed phrase of our own.
    Phrase(&'static str),
    /// Two short notes: listening for the request. Speech here would cover its first words.
    Chime,
}

enum Say {
    /// One sentence of a streamed chat answer; an unverifiable one is withheld on its own.
    Sentence(String),
    /// A fixed phrase. Skipped if the answer is already waiting or audio is still queued.
    Progress(&'static str),
    Notice(String),
    /// A request for approval: spoken whole, and not cut off by talking over it. Only an explicit "stop" ends it.
    Approval(String),
    /// A verified answer: every sentence must pass, or none is read.
    Answer { sentences: Vec<String>, labels: Vec<String> },
}

pub const NOT_CAUGHT: &str = "I didn't catch that.";

const WITHHELD: &str = "Part of this answer is shown on screen only.";

fn ms(from: Instant, to: Instant) -> f64 {
    (to.saturating_duration_since(from).as_secs_f64() * 1e4).round() / 10.0
}

#[derive(Debug, PartialEq)]
pub enum Choice {
    First,
    Second,
    /// "None is correct", "neither", "both are wrong", "no", "cancel": the pending request is discarded.
    No,
    /// "Let me repeat": the pending request is discarded and the user goes again.
    Repeat,
    /// "First or second": nothing was chosen, ask once more.
    Unclear,
}

/// Only a short, explicit reply answers "which did you mean?"; anything else is treated as the question asked again.
/// Never goes to a language model: these words are the state machine's, not a question.
pub fn spoken_choice(reply: &str) -> Option<Choice> {
    let w: Vec<String> = reply.to_lowercase().replace(['\'', '’'], "")
        .split(|c: char| !c.is_alphanumeric()).filter(|w| !w.is_empty()).map(String::from).collect();
    let has = |x: &str| w.iter().any(|v| v == x);
    let any = |xs: &[&str]| xs.iter().any(|x| has(x));
    if w.is_empty() || w.len() > 8 || any(&["what", "how", "when", "where", "who", "why", "which", "whose", "can", "could", "does", "did", "show", "list"]) {
        return None;
    }
    if any(&["repeat", "again", "retry"]) || (has("let") && has("me") && any(&["say", "try", "start", "go"])) {
        return Some(Choice::Repeat);
    }
    let second = any(&["second", "2", "2nd", "two", "other"]);
    // "one" alone means the first reading, but "the second one" does not.
    let first = any(&["first", "1", "1st"]) || (has("one") && !second && !has("no"));
    if first && second && !any(&["no", "none", "neither"]) {
        return Some(Choice::Unclear);
    }
    // "no one paid in July" is a sentence, not a refusal.
    let bare_no = has("no") && w.len() <= 4 && !w.windows(2).any(|p| p[0] == "no" && p[1] == "one");
    let rejects = any(&["neither", "none", "cancel", "stop", "nope", "discard", "nevermind", "wrong", "incorrect", "both"])
        || any(&["not", "isnt", "dont", "wasnt", "didnt", "arent"]) || bare_no;
    if rejects {
        // "no, the second" still chooses.
        if second && has("no") && !any(&["neither", "none", "both", "not", "wrong"]) {
            return Some(Choice::Second);
        }
        return Some(Choice::No);
    }
    if second {
        return Some(Choice::Second);
    }
    if first || any(&["yes", "yeah", "yep", "yup", "correct", "right", "sure", "confirm", "confirmed"]) {
        return Some(Choice::First);
    }
    None
}

/// A complete question is not "unfinished" merely because the turn model hesitated or a mark is missing:
/// only a text that stops on a word which cannot end a sentence is. Whisper writes a full stop after a cut-off
/// ("...what is the."), so a full stop proves nothing; a question mark with a dangling article or conjunction does not either.
pub fn looks_unfinished(text: &str) -> bool {
    let t = text.trim().trim_end_matches(['"', '\'', ')']).trim_end();
    if t.is_empty() {
        return false;
    }
    if t.ends_with([',', '-', ':', ';', '…']) || t.ends_with("...") {
        return true;
    }
    let question = t.ends_with('?');
    let last = t.trim_end_matches(['.', '?', '!']).split(|c: char| !c.is_alphanumeric() && c != '\'').filter(|w| !w.is_empty()).last().unwrap_or("").to_lowercase();
    // These cannot end a question ("what is it made of?" and "what is it for?" can, so of/for/in are not here).
    const NEVER_LAST: [&str; 13] = ["the", "a", "an", "and", "or", "but", "than", "between", "my", "our", "your", "their", "versus"];
    // After a full stop or no mark at all, prepositions and auxiliaries are also a cut-off.
    const CUT_OFF: [&str; 22] = ["of", "to", "in", "on", "at", "for", "from", "with", "by", "is", "was", "are", "were", "what", "which", "that",
                                 "if", "as", "about", "into", "because", "then"];
    NEVER_LAST.contains(&last.as_str()) || (!question && CUT_OFF.contains(&last.as_str()))
}

/// Seconds of speech a transcript can plausibly come from: people do not exceed about five words a second.
pub fn words_fit_audio(text: &str, seconds: f64) -> bool {
    let words = text.split_whitespace().count() as f64;
    words <= 3.0 + seconds * 5.0
}

/// Text recognizers are known to invent from silence or weak speech. Only when it is all that was "said": a request about
/// those words ("who wrote please subscribe in the memo?") is a request.
pub fn is_known_hallucination(text: &str) -> bool {
    let t = words_of(text).join(" ");
    let mut rest = format!(" {t} ");
    for p in ["thanks for watching", "thank you for watching", "please subscribe to the channel", "please subscribe", "like and subscribe"] {
        rest = rest.replace(&format!(" {p} "), " ");
    }
    let only_phrases = rest != format!(" {t} ") && rest.split_whitespace().all(|w| matches!(w, "and" | "so" | "okay" | "ok" | "bye" | "thank" | "thanks" | "you"));
    let credit = (t.starts_with("subtitles by ") || t.starts_with("transcribed by ")) && t.split(' ').count() <= 6;
    only_phrases || credit || t.starts_with("i am kivon and i") || t.contains(" i am kivon and i ")
}

/// Short phrases the larger recognisers write when the audio holds no speech at all (measured on pure noise). Real speech
/// sounds the same, so they are dropped only when the second recogniser heard nothing.
pub fn is_silence_filler(text: &str) -> bool {
    let t: String = text.to_lowercase().chars().filter(|c| c.is_alphabetic() || *c == ' ').collect();
    matches!(t.trim(), "thank you" | "thanks" | "okay" | "ok" | "you" | "bye" | "so")
}

/// A reading that cannot belong to this audio. Never read aloud or sent.
pub fn implausible(text: &str, seconds: f64) -> bool {
    is_known_hallucination(text) || !words_fit_audio(text, seconds)
}

pub fn is_acceptance(text: &str) -> bool {
    let t: String = text.to_lowercase().chars().map(|c| if c.is_alphanumeric() { c } else { ' ' }).collect::<String>().split_whitespace().collect::<Vec<_>>().join(" ");
    matches!(t.as_str(), "yes" | "yeah" | "yep" | "yup" | "sure" | "okay" | "ok" | "go ahead" | "please do" | "yes please" | "do it" | "sounds good" | "please" | "sure go ahead" | "yes go ahead" | "yeah sure" | "why not")
}

/// "Say that again", "repeat that", "explain that again": the user wants the last answer, not a new question.
/// Only the verified answer already given is repeated; nothing is generated or rephrased.
pub fn is_repeat_request(text: &str) -> bool {
    let t: String = text.to_lowercase().chars().map(|c| if c.is_alphanumeric() { c } else { ' ' }).collect::<String>().split_whitespace().collect::<Vec<_>>().join(" ");
    let t = t.trim_start_matches("please ").trim_start_matches("okay ").trim_start_matches("ok ").trim_start_matches("sorry ")
        .trim_start_matches("can you ").trim_start_matches("could you ").trim_start_matches("please ").trim_end_matches(" please");
    matches!(t, "say that again" | "say it again" | "repeat that" | "repeat it" | "repeat the answer" | "explain that again" | "what did you say"
        | "what did you just say" | "repeat the important part" | "repeat the summary" | "come again" | "pardon" | "say again" | "one more time" | "tell me again" | "read that again")
}

/// "Okay." and "You're welcome." are not answers: "say that again" means what came before them.
pub fn is_courtesy(r: &docket_proto::api::AskResult) -> bool {
    r.citations.is_empty() && r.answer.split_whitespace().count() <= 7 && !r.answer.chars().any(|c| c.is_ascii_digit())
        && ["okay", "you're welcome", "you’re welcome", "i'm listening", "alright", "sure"].iter().any(|p| r.answer.to_lowercase().starts_with(p))
}

fn words_of(text: &str) -> Vec<String> {
    text.to_lowercase().split(|c: char| !c.is_alphanumeric()).filter(|w| !w.is_empty()).map(str::to_string).collect()
}

/// Figures are written differently by the voice ("ten thousand four hundred fifty") and by a recogniser ("$10,450"), so
/// the comparison is made on the other words.
fn is_figure(w: &str) -> bool {
    w.chars().any(|c| c.is_ascii_digit())
        || matches!(w, "zero" | "one" | "two" | "three" | "four" | "five" | "six" | "seven" | "eight" | "nine" | "ten" | "eleven" | "twelve"
            | "thirteen" | "fourteen" | "fifteen" | "sixteen" | "seventeen" | "eighteen" | "nineteen" | "twenty" | "thirty" | "forty" | "fifty"
            | "sixty" | "seventy" | "eighty" | "ninety" | "hundred" | "thousand" | "million" | "billion" | "lakh" | "crore" | "dollars" | "rupees")
}

/// Echo is recognised imperfectly: "price" for "prices", "spread" for "spreadsheet".
fn same_word(a: &str, b: &str) -> bool {
    a == b || (a.len().min(b.len()) >= 4 && (a.starts_with(b) || b.starts_with(a)))
}

/// Whether what was "heard" is our own reply coming back through the microphone: about two in three of its words appear,
/// in order, within an equally long stretch of something just said. A person talking over the reply adds words of their own.
pub fn is_own_voice<'a>(heard: &str, said: impl IntoIterator<Item = &'a String>) -> bool {
    let spoken_words = |t: &str| {
        let mut w = words_of(t);
        if w.iter().any(|w| !is_figure(w)) {
            w.retain(|w| !is_figure(w));
        }
        w
    };
    let heard = spoken_words(heard);
    let said: Vec<String> = said.into_iter().flat_map(|s| spoken_words(s)).collect();
    if heard.is_empty() || said.is_empty() {
        return false;
    }
    let need = if heard.len() <= 2 { heard.len() } else { (heard.len() * 13 + 19) / 20 };
    said.windows((heard.len() + 1).min(said.len())).any(|window| {
        // Longest common subsequence of the two word lists.
        let mut row = vec![0usize; window.len() + 1];
        for h in &heard {
            let mut diagonal = 0;
            for (j, w) in window.iter().enumerate() {
                let above = row[j + 1];
                row[j + 1] = if same_word(h, w) { diagonal + 1 } else { above.max(row[j]) };
                diagonal = above;
            }
        }
        row[window.len()] >= need
    })
}

/// Library documents an answer cites (web sources are not library evidence).
fn cited(r: &docket_proto::api::AskResult) -> Vec<String> {
    r.citations.iter().filter(|c| !c.label.starts_with("[web")).map(|c| c.source_display_name.clone())
        .filter(|n| !n.starts_with("http")).collect()
}

/// What is said instead of repeating an answer whose evidence has gone or changed.
fn withdrawn() -> docket_proto::api::AskResult {
    serde_json::from_value(json!({"answer": "I can't repeat that: the document it came from has changed or is no longer in your library. Ask again for a current answer.",
                                  "citations": [], "abstained": true, "abstention_reason": "KIVON_SOURCE_GONE"}))
        .expect("a fixed, valid result")
}

pub fn same_recogniser(core: &Core) -> bool {
    core.checker.as_ref().is_some_and(|c| c.name() == core.stt.name())
}

/// Why a second recognizer should hear this utterance, or None when the primary's reading is enough.
fn second_opinion_reason(core: &Core, main: &Transcript, secs: f64, words: &[(String, f64)]) -> Option<&'static str> {
    if core.checker.is_none() {
        return None;
    }
    if core.confirm == Confirm::Always {
        return Some("always");
    }
    // Without a free GPU both are the same model: a second pass would repeat the first, not check it.
    if same_recogniser(core) {
        return None;
    }
    if secs < 2.5 {
        return Some("short utterance");
    }
    if implausible(&main.text, secs) {
        return Some("implausible for the audio");
    }
    if words.iter().any(|(_, p)| *p < 0.5) {
        return Some("hesitant word");
    }
    if is_silence_filler(&main.text) {
        return Some("possible invention from noise");
    }
    let material = wording::handle(&json!({"op": "material", "text": main.text, "vocabulary": core.brain.vocabulary()}))["material"]
        .as_bool().unwrap_or(true);
    material.then_some("figure, period, unit, negation or document name")
}

/// Word confidences for the request alone. The wake phrase was verified and removed separately, so a doubtful word inside
/// it ("K1" for "Kivon") must not make the command look uncertain.
pub fn command_words(words: &[(String, f64)], prefix: Option<&str>) -> Vec<(String, f64)> {
    let Some(prefix) = prefix else { return words.to_vec() };
    let mut left = prefix.chars().filter(|c| c.is_alphanumeric()).count() as i64;
    let mut out = Vec::new();
    for (w, p) in words {
        if left > 0 {
            left -= w.chars().filter(|c| c.is_alphanumeric()).count() as i64;
            continue;
        }
        out.push((w.clone(), *p));
    }
    out
}

/// The spoken question. Whole sentences: a bare differing figure read on its own is hard to follow.
fn clarification(fix: &Value) -> String {
    let text = fix["text"].as_str().unwrap_or("");
    match fix["alternative"].as_str() {
        Some(other) => format!("I want to check. First: {text} Or second: {other} Say first, or second."),
        None => format!("I want to check. Did you ask: {text} Say yes, no, or ask again."),
    }
}

/// Runs a turn to completion or cancellation and returns its timings in milliseconds from the end of input.
pub fn run_turn(core: &Core, turn: &Turn, input: Input, show: bool) -> anyhow::Result<Value> {
    let submitted = Instant::now();
    let ev = &core.events;
    let mut t = serde_json::Map::new();
    let pressed = core.pressed.swap(false, Ordering::SeqCst);
    let doubtful = core.doubtful.swap(false, Ordering::SeqCst);
    let cut_off = core.cut_off.swap(false, Ordering::SeqCst);
    let mut recognised: Option<Value> = None;
    let (question, origin) = match input {
        Input::Text(q) => (q, submitted),
        Input::Confirmed(q, meta) => {
            recognised = Some(meta);
            (q, submitted)
        }
        Input::Chime => {
            chime(core, turn);
            return Ok(Value::Object(t));
        }
        Input::Phrase(p) => {
            say_now(core, turn, p)?;
            return Ok(Value::Object(t));
        }
        Input::Audio(pcm, ended) => {
            t.insert("submit".into(), json!(ms(ended, submitted)));
            t.insert("utterance_s".into(), json!(pcm.len() as f64 / 16000.0));
            // One primary recognizer. The second runs only when a wrong word could matter or the primary cannot be trusted:
            // a short clip (where recognizers invent text), a figure/period/unit/negation/document name, a hesitant word,
            // or text longer than the audio could hold. Plain questions skip it: less compute, less spurious disagreement.
            ev.transcribing.store(true, Ordering::SeqCst);
            let main = core.stt.transcribe(&pcm, &turn.cancel);
            ev.transcribing.store(false, Ordering::SeqCst);
            // One recogniser failing is not the end of the request: a different one is tried, and what it heard is asked about.
            let mut primary_failed = false;
            let main: Transcript = match (main, &core.checker) {
                (Ok(t), _) => t,
                (Err(e), Some(c)) if !turn.cancel.is_cancelled() && !same_recogniser(core) => {
                    ev.content(turn, "recogniser_failed", json!({"which": "primary", "error": e.to_string()}));
                    primary_failed = true;
                    c.transcribe(&pcm, &turn.cancel)?
                }
                (Err(e), _) => return Err(e),
            };
            ev.stamp(Stage::AsrFinal);
            let secs = pcm.len() as f64 / 16000.0;
            let woke_early = crate::wake::parse(&main.text, &core.wake_names).filter(|w| !w.command.is_empty());
            let cmd_words = command_words(&main.words, woke_early.as_ref().map(|w| w.prefix.as_str()));
            let why = second_opinion_reason(core, &main, secs, &cmd_words).filter(|_| !primary_failed);
            let second = match (&core.checker, why) {
                (Some(c), Some(_)) => Some(c.transcribe(&pcm, &turn.cancel)),
                _ => None,
            };
            t.insert("second_recognizer".into(), json!(why.unwrap_or("not needed")));
            let second = match second {
                Some(Err(e)) if !turn.cancel.is_cancelled() => {
                    ev.content(turn, "recogniser_failed", json!({"which": "second", "error": e.to_string()}));
                    None
                }
                other => other.transpose()?,
            };
            // The wake phrase is not part of the request. The raw transcripts are kept; only the verified prefix is removed.
            let mut raw = main.text.clone();
            if core.named_interrupt.swap(false, Ordering::SeqCst) {
                match crate::wake::after_name(&raw, &core.spot_names) {
                    // just the name, or the name and "stop": stay quiet and listen
                    Some(rest) if rest.is_empty() || rest.trim_end_matches(['.', '!']).to_lowercase().starts_with("stop") && rest.split_whitespace().count() == 1 => return Ok(Value::Object(t)),
                    Some(rest) => raw = rest,
                    None => {}
                }
            }
            let strip = |t: &str| crate::wake::parse(t, &core.wake_names).filter(|w| !w.command.is_empty());
            let woke = strip(&raw);
            let heard = woke.as_ref().map(|w| w.command.clone()).unwrap_or_else(|| raw.clone());
            // A very quiet recording that reads as a filler phrase is noise, not a request.
            let heard = if doubtful && is_silence_filler(&heard) { String::new() } else { heard };
            if heard.trim().is_empty() {
                ev.note_heard("no_speech", "");
                if pressed {
                    say_now(core, turn, NOT_CAUGHT)?;
                    return Ok(Value::Object(t));
                }
            } else {
                ev.note_heard("taken", heard.trim());
            }
            let second_text = second.as_ref().map(|s| strip(&s.text).map(|w| w.command).unwrap_or_else(|| s.text.clone()));
            // A recognizer that writes more than the audio could hold, or a phrase it is known to invent, is not evidence.
            let seconds = pcm.len() as f64 / 16000.0;
            let (bad_main, bad_second) = (implausible(&raw, seconds), second_text.as_deref().is_some_and(|s| implausible(s, seconds)));
            if is_silence_filler(&heard) && second_text.as_deref().is_some_and(|s| s.trim().is_empty()) {
                ev.content(turn, "transcript_discarded", json!({"raw_transcript": raw, "second": "", "seconds": seconds, "why": "noise"}));
                return Ok(Value::Object(t));
            }
            let mut discarded: Option<&str> = None;
            let (raw, heard, second_text) = match (bad_main, bad_second) {
                (false, false) => (raw, heard, second_text),
                // The other recognizer is all there is: it is used, but never without asking.
                (true, false) if second_text.as_deref().is_some_and(|s| !s.trim().is_empty()) => {
                    discarded = Some("the first recognizer wrote more than the audio could hold");
                    let s = second_text.clone().unwrap();
                    (s.clone(), s, None)
                }
                (false, true) => (raw, heard, None),
                _ => {
                    ev.content(turn, "transcript_discarded", json!({"raw_transcript": raw, "second": second_text, "seconds": seconds}));
                    say_now(core, turn, "Sorry, I didn't catch that. Please say it again.")?;
                    return Ok(Value::Object(t));
                }
            };
            // A flag set when a held sentence was sent after waiting; it belongs to this utterance only.
            let held_sent = core.unfinished.swap(false, Ordering::SeqCst);
            t.insert("transcript".into(), json!(ms(ended, Instant::now())));
            if let Some(s) = &second {
                t.insert("heard_second".into(), json!(s.text));
            }
            // A reply to "which did you mean?" is matched before anything else.
            let mut waiting = core.awaiting.lock().unwrap().take();
            if let Some(p) = waiting.take_if(|p| !p.current(core)) {
                ev.content(turn, "transcript_decision", json!({"original": p.original, "how": "expired"}));
            }
            if let Some(mut p) = waiting {
                if let Some(choice) = spoken_choice(&heard) {
                    let sent = match choice {
                        Choice::First => Some(p.proposed.clone()),
                        Choice::Second => Some(p.alternative.clone().unwrap_or_else(|| p.proposed.clone())),
                        Choice::No | Choice::Repeat | Choice::Unclear => None,
                    };
                    ev.content(turn, "transcript_decision", json!({"original": p.original, "reply": heard, "sent": sent, "choice": format!("{choice:?}")}));
                    match (sent, choice) {
                        (Some(q), _) => {
                            core.confirm_rounds.store(0, Ordering::SeqCst);
                            return run_turn(core, turn, Input::Confirmed(q, p.heard), show);
                        }
                        (None, Choice::Unclear) if p.strikes < 1 => {
                            p.strikes += 1;
                            *core.awaiting.lock().unwrap() = Some(p);
                            say_now(core, turn, "Please say first, second, or none.")?;
                        }
                        (None, Choice::Repeat) => {
                            core.confirm_rounds.store(0, Ordering::SeqCst);
                            say_now(core, turn, "Go ahead.")?;
                        }
                        (None, _) => {
                            core.confirm_rounds.store(0, Ordering::SeqCst);
                            say_now(core, turn, "Okay. Please say it again.")?;
                        }
                    }
                    return Ok(Value::Object(t));
                }
                // Anything else replaces the question that was waiting.
                ev.content(turn, "transcript_decision", json!({"original": p.original, "how": "replaced"}));
            }
            if woke.is_none() && crate::wake::wake(&raw, &core.wake_names) == Some(false) {
                chime(core, turn);
                return Ok(Value::Object(t));
            }
            let mut fix = wording::handle(&json!({"op": "stt", "text": heard, "alternative": second_text,
                "words": cmd_words, "vocabulary": core.brain.vocabulary()}));
            let text = fix["text"].as_str().unwrap_or(&heard).to_string();
            if let Some(o) = fix.as_object_mut() {
                o.insert("raw_transcript".into(), json!(raw));
                o.insert("wake_prefix".into(), json!(woke.as_ref().map(|w| w.prefix.clone())));
            }
            if !ev.content(turn, "transcript", fix.clone()) {
                return Ok(Value::Object(t));
            }
            // The kernel keeps what was heard next to what was sent, and asks when a short utterance is doubtful.
            let meta = json!({"raw": raw, "confidence": cmd_words.iter().map(|w| w.1).fold(None::<f64>, |a, b| Some(a.map_or(b, |a| a.min(b)))),
                              "second": second_text});
            recognised = Some(meta.clone());
            let heard = raw;
            if show {
                println!("\nYou said: {heard}");
                if text != heard {
                    println!("   read as: {text}");
                }
                for f in fix["flags"].as_array().into_iter().flatten() {
                    println!("   check: {} ({})", f["span"].as_str().unwrap_or(""), f["why"].as_str().unwrap_or(""));
                }
            }
            if crate::wake::is_stop_listening(&text) {
                core.deafen.store(true, Ordering::SeqCst);
                say_now(core, turn, "Okay, I've stopped listening.")?;
                return Ok(Value::Object(t));
            }
            if !core.wake_names.is_empty() && crate::wake::is_sleep_request(&text) {
                core.sleep.store(true, Ordering::SeqCst);
                // In push-to-talk there is nothing to put to sleep: it only listens when pressed.
                say_now(core, turn, if core.push_to_talk.load(Ordering::SeqCst) { "Okay." } else { "Going to sleep." })?;
                return Ok(Value::Object(t));
            }
            let mut risks: Vec<String> = fix["risks"].as_array().into_iter().flatten().filter_map(|r| r.as_str().map(String::from)).collect();
            if let Some(why) = discarded {
                risks.push(why.into());
            }
            if doubtful {
                risks.push("very quiet or unclear".into());
            }
            if primary_failed {
                risks.push("the first recognizer failed".into());
            }
            // The second recogniser hearing nothing is a sign the words were invented, when the recording is weak as well.
            if second_text.as_deref().is_some_and(|s| s.trim().is_empty()) && (seconds < 2.5 || cmd_words.iter().any(|w| w.1 < 0.6)) {
                risks.push("the second recognizer heard nothing".into());
            }
            if cut_off {
                core.events.say_on_screen("That reached the 30 second limit, so part of it may be missing.");
                risks.push("cut off at the length limit".into());
            }
            if held_sent && looks_unfinished(&text) {
                risks.push("the sentence sounded unfinished".into());
            }
            let ask = core.confirm == Confirm::Always || (core.confirm == Confirm::Risky && !risks.is_empty());
            t.insert("risks".into(), json!(risks));
            if ask && !text.trim().is_empty() && core.confirm_rounds.fetch_add(1, Ordering::SeqCst) >= 2 {
                // Two questions in a row and still unsure: stop asking. Nothing is sent and nothing is waiting.
                core.confirm_rounds.store(0, Ordering::SeqCst);
                ev.content(turn, "confirmation_limit", json!({"heard": heard, "risks": risks}));
                say_now(core, turn, "I'm still not sure I heard that right. Please check the screen, or type the question.")?;
                return Ok(Value::Object(t));
            }
            if ask && !text.trim().is_empty() {
                let alternative = fix["alternative"].as_str().map(String::from);
                ev.content(turn, "needs_confirmation", json!({"original": heard, "proposed": text, "alternative": alternative, "risks": risks}));
                t.insert("needs_confirmation".into(), json!(true));
                t.insert("heard".into(), json!(heard));
                if show {
                    println!("\nWhich did you mean? ({})\n  1: {text}", risks.join(", "));
                    if let Some(a) = &alternative {
                        println!("  2: {a}");
                    }
                    println!("Say \"first\"{}, \"no\", or ask again. Keys: Enter = 1,{} e <text> = correct, x = discard",
                             if alternative.is_some() { " or \"second\"" } else { "" }, if alternative.is_some() { " 2," } else { "" });
                }
                let question = clarification(&fix);
                *core.awaiting.lock().unwrap() = Some(Pending { original: heard, proposed: text, alternative, strikes: 0, heard: meta,
                                                                at: Instant::now(), context: core.brain.context_stamp() });
                let spoken = wording::handle(&json!({"op": "tts", "text": question}));
                say_now(core, turn, spoken["spoken"].as_str().unwrap_or(speech_plan::CHECK_TRANSCRIPT))?;
                return Ok(Value::Object(t));
            }
            core.confirm_rounds.store(0, Ordering::SeqCst);
            t.insert("heard".into(), json!(heard));
            t.insert("question".into(), json!(text));
            (text, ended)
        }
    };
    // An offer is accepted only by an explicit yes; any other utterance withdraws it.
    let owned = core.brain.owns_conversation();
    let pending_offer = core.offer.lock().unwrap().take();
    let question = match pending_offer {
        Some(o) if is_acceptance(&question) => {
            ev.content(turn, "offer_accepted", json!({"said": question, "asked": o}));
            o
        }
        _ => question,
    };
    if question.trim().is_empty() {
        ev.content(turn, "no_speech", Value::Null);
        if show {
            println!("(nothing recognized)");
        }
        return Ok(Value::Object(t));
    }

    // An approval prompt asked for now is not to be said once everything has been stopped.
    let stops = core.player.stops();
    core.player.begin(turn.id);
    // A cancel that landed just before `begin` must not leave the queue open for this turn.
    if turn.cancel.is_cancelled() {
        core.player.flush();
    }
    let keep_names = wording::handle(&json!({"op": "sources", "names": [], "question": question}))["asked"].as_bool().unwrap_or(false);
    let (tx, rx) = bounded::<Say>(64);
    let history = core.history.lock().unwrap().clone();
    let mut answer = String::new();
    let answer_ready = AtomicBool::new(false);

    let acked = AtomicBool::new(false);
    let (outcome, spoken) = std::thread::scope(|scope| {
        let ready = &answer_ready;
        let speaker = scope.spawn(move || -> anyhow::Result<Value> {
            let mut s = serde_json::Map::new();
            let (mut withheld, mut sentences, mut blocked, mut said) = (false, 0u32, 0u32, Vec::<String>::new());
            for item in rx {
                if turn.cancel.is_cancelled() {
                    break;
                }
                let mut queue: Vec<(String, &str)> = Vec::new();
                match item {
                    Say::Sentence(text) => {
                        let n = wording::handle(&json!({"op": "tts", "text": text, "keep_names": keep_names}));
                        match n["spoken"].as_str() {
                            Some("") => {}
                            Some(x) => queue.push((x.to_string(), "answer")),
                            None => {
                                blocked += 1;
                                ev.content(turn, "speech_withheld", json!({"text": text, "issues": n["issues"]}));
                                if !std::mem::replace(&mut withheld, true) {
                                    queue.push((WITHHELD.to_string(), "notice"));
                                }
                            }
                        }
                    }
                    Say::Answer { sentences: parts, labels } => {
                        for text in parts {
                            let n = wording::handle(&json!({"op": "tts", "text": text, "labels": labels, "keep_names": keep_names}));
                            match n["spoken"].as_str() {
                                Some("") => {}
                                Some(x) => queue.push((x.to_string(), "answer")),
                                None => {
                                    blocked += 1;
                                    ev.content(turn, "speech_withheld", json!({"text": text, "issues": n["issues"]}));
                                }
                            }
                        }
                        // Reading part of an answer could drop its qualification, so it is all or nothing.
                        if blocked > 0 {
                            queue = vec![(speech_plan::UNREADABLE.to_string(), "notice")];
                        }
                    }
                    Say::Progress(p) => {
                        if !ready.load(Ordering::SeqCst) && core.player.queued() == 0 {
                            queue.push((p.to_string(), "progress"));
                        }
                    }
                    // Task numbers, names and identifiers in a notice are put in words like those in an answer.
                    Say::Notice(p) => queue.push((spoken_notice(&p, "There's a notice on your screen."), "notice")),
                    Say::Approval(p) => queue.push((spoken_notice(&p, "Something is waiting for your approval. It's on your screen."), "approval")),
                }
                for (speech, kind) in queue.into_iter().filter(|q| !q.0.is_empty()) {
                    // An acknowledgment is dropped if the person is talking; the answer waits for them to finish.
                    if kind == "progress" && core.hearing.load(Ordering::SeqCst) {
                        continue;
                    }
                    let held = Instant::now();
                    while core.hearing.load(Ordering::SeqCst) && !turn.cancel.is_cancelled() && held.elapsed().as_secs() < 8 {
                        std::thread::sleep(std::time::Duration::from_millis(20));
                    }
                    if turn.cancel.is_cancelled() || !ev.content(turn, "speak", json!({"spoken": speech, "kind": kind})) {
                        break;
                    }
                    if kind != "progress" {
                        sentences += 1;
                        said.push(speech.clone());
                        let ahead = core.player.queued() as f64 / core.player.rate as f64 * 1000.0;
                        s.entry("answer_queued_behind_ms").or_insert_with(|| json!(ahead.round()));
                    }
                    let first = if kind == "progress" { "announcement_first_chunk" } else { "tts_first_chunk" };
                    let mut on_first = || {
                        s.entry(first).or_insert_with(|| json!(ms(origin, Instant::now())));
                        if !turn.cancel.is_cancelled() {
                            ev.enter(crate::turn_policy::Phase::Speaking);
                            // "One moment" is not the answer: it has its own timing above.
                            if kind != "progress" {
                                ev.stamp(Stage::TtsFirstAudio);
                            }
                        }
                    };
                    if kind == "approval" {
                        synth_protected(core, turn, &speech, stops, &mut on_first)?;
                    } else {
                        synth(core, turn, &speech, kind != "progress", &mut on_first)?;
                    }
                }
                // Silence until the next item is expected, not a gap in this one.
                core.player.close(turn.id);
            }
            s.insert("sentences".into(), json!(sentences));
            s.insert("sentences_withheld".into(), json!(blocked));
            s.insert("spoken".into(), json!(said));
            Ok(Value::Object(s))
        });

        // The acknowledgment: spoken once, after half a second without an answer, so the user knows the request was heard.
        // It promises nothing (no "found it", no figure) and is skipped whenever the answer is already on its way.
        scope.spawn({
            let (tx, acked, ready, question) = (tx.clone(), &acked, &answer_ready, &question);
            move || {
                for _ in 0..5 {
                    std::thread::sleep(std::time::Duration::from_millis(100));
                    if ready.load(Ordering::SeqCst) || turn.cancel.is_cancelled() || acked.load(Ordering::SeqCst) {
                        return;
                    }
                }
                if !acked.swap(true, Ordering::SeqCst) {
                    let _ = tx.send(Say::Progress(speech_plan::acknowledgment(question, turn.id)));
                }
            }
        });
        let mut chunks = Chunker::default();
        let mut announced: Vec<&str> = Vec::new();
        let mut started = false;
        let replay = if !owned && is_repeat_request(&question) { core.last_result.lock().unwrap().clone() } else { None };
        // A kept answer is repeated only while what it cites is still in the library, unchanged.
        let replay = replay.map(|(r, stamp)| if core.brain.evidence_stamp(&cited(&r)).is_some_and(|now| now == stamp) { r } else {
            *core.last_result.lock().unwrap() = None;
            withdrawn()
        });
        let outcome = if let Some(r) = replay {
            Ok(Outcome { meta: json!({"replayed": true}), verified: Some(Box::new(r)), ..Default::default() })
        } else { ev.stamp(Stage::Intent); core.brain.heard(recognised.take()); core.brain.answer(&history, &question, &turn.cancel, &mut |p| match p {
            Progress::Token(tok) => {
                ev.stamp(Stage::FirstToken);
                t.entry("llm_first_token").or_insert_with(|| json!(ms(origin, Instant::now())));
                if !ev.content(turn, "token", json!(tok)) {
                    return;
                }
                if show {
                    use std::io::Write;
                    if !std::mem::replace(&mut started, true) {
                        print!("Assistant: ");
                    }
                    print!("{tok}");
                    let _ = std::io::stdout().flush();
                }
                answer.push_str(tok);
                acked.store(true, Ordering::SeqCst); // the answer itself is being said: no "one moment" after it
                for c in chunks.push(tok) {
                    t.entry("first_sentence").or_insert_with(|| json!(ms(origin, Instant::now())));
                    let _ = tx.send(Say::Sentence(c));
                }
            }
            Progress::Phase(phase) => {
                if !ev.content(turn, "phase", json!(phase)) {
                    return;
                }
                t.entry("first_phase").or_insert_with(|| json!(ms(origin, Instant::now())));
                if show {
                    println!("  [{}]", phase.label());
                }
                if let Some(a) = announcement(phase).filter(|a| !announced.contains(a)) {
                    announced.push(a);
                    if !acked.swap(true, Ordering::SeqCst) {
                        let _ = tx.send(Say::Progress(speech_plan::acknowledgment(&question, turn.id)));
                    }
                }
            }
        }) };
        if !turn.cancel.is_cancelled() {
            // What was streamed is said before anything about the result.
            if let Some(c) = chunks.finish() {
                t.entry("first_sentence").or_insert_with(|| json!(ms(origin, Instant::now())));
                let _ = tx.send(Say::Sentence(c));
            }
            if let Ok(o) = &outcome {
                core.clarifying.store(o.asks, Ordering::SeqCst);
                for a in &o.approvals {
                    let _ = tx.send(Say::Approval(a.clone()));
                }
                if let Some(r) = &o.verified {
                    answer_ready.store(true, Ordering::SeqCst);
                    if !r.abstained && !is_courtesy(r) {
                        *core.last_result.lock().unwrap() = core.brain.evidence_stamp(&cited(r)).map(|stamp| ((**r).clone(), stamp));
                    }
                    t.insert("result".into(), json!(ms(origin, Instant::now())));
                    if ev.content(turn, "result", json!(r)) {
                        if show {
                            print_result(&core.assistant, r);
                        }
                        if r.abstention_reason.as_deref() == Some("KIVON_SLEEP") {
                            core.sleep.store(true, Ordering::SeqCst);
                        }
                        answer = r.answer.clone();
                        // Part of it may have been said already, from drafts. Only the rest is said; if the finished reply
                        // is a different one, that is said before it.
                        let rest = r.answer.strip_prefix(o.said.as_str()).filter(|_| !o.said.is_empty())
                            .map(|rest| docket_proto::api::AskResult { answer: rest.trim().to_string(), ..(**r).clone() });
                        if !o.said.is_empty() && rest.is_none() {
                            let _ = tx.send(Say::Notice("Let me correct that.".into()));
                        }
                        let drafted = rest.is_some();
                        let mut plan = speech_plan::plan(rest.as_ref().unwrap_or(r));
                        // What is said is composed from the verified answer (inventories, lists, refusals, long answers); the screen
                        // keeps the whole of it. A computed difference has its own exact wording, and a warned answer is read in full.
                        if !drafted && !r.answer.contains("Difference (first minus second)") && speech_plan::page_summary(r).is_none() {
                            let warned = !r.warning_codes.is_empty() || r.completeness.as_ref().is_some_and(|c| c.status != "verified");
                            {
                                let v = wording::handle(&json!({"op": "compose", "question": question, "answer": r.answer,
                                                                "abstained": r.abstained, "warned": warned}));
                                let composed: Vec<String> = v["sentences"].as_array().into_iter().flatten().filter_map(|x| x.as_str().map(String::from)).collect();
                                if !composed.is_empty() {
                                    ev.content(turn, "composed", json!({"sentences": composed}));
                                    plan.answer = composed;
                                    // The composition already says whether the full list is on the screen.
                                    plan.notices.retain(|n| *n != speech_plan::IS_LIST);
                                }
                            }
                        }
                        // Someone who is only listening must hear that an answer is doubtful before hearing it.
                        let (first, after): (Vec<_>, Vec<_>) = plan.notices.into_iter()
                            .partition(|n| *n == speech_plan::INCOMPLETE || *n == speech_plan::WARNINGS);
                        for n in first {
                            let _ = tx.send(Say::Notice(n.to_string()));
                        }
                        if !plan.answer.is_empty() {
                            let _ = tx.send(Say::Answer { sentences: plan.answer, labels: plan.labels });
                        }
                        for n in after {
                            let _ = tx.send(Say::Notice(n.to_string()));
                        }
                        if !r.abstained {
                            let mut names: Vec<String> = r.citations.iter().map(|c| c.source_display_name.clone()).filter(|n| !n.is_empty()).collect();
                            names.dedup();
                            names.sort();
                            names.dedup();
                            // Mail is named once, not message by message with its subject and address.
                            if names.iter().any(|n| n.starts_with("Email from ")) {
                                names.retain(|n| !n.starts_with("Email from "));
                                let said = core.last_sources.lock().unwrap().iter().any(|n| n == "your mail");
                                if keep_names || !said {
                                    let _ = tx.send(Say::Notice("That's from your mail.".into()));
                                }
                                if names.is_empty() {
                                    *core.last_sources.lock().unwrap() = vec!["your mail".into()];
                                }
                            }
                            // A web page is named as such: its title and address are on screen, not read out.
                            if names.iter().any(|n| n.starts_with("Web page: ")) {
                                names.retain(|n| !n.starts_with("Web page: "));
                                let said = core.last_sources.lock().unwrap().iter().any(|n| n == "the web page");
                                if keep_names || !said {
                                    let _ = tx.send(Say::Notice("That's from the web page.".into()));
                                }
                                if names.is_empty() {
                                    *core.last_sources.lock().unwrap() = vec!["the web page".into()];
                                }
                            }
                            let changed = *core.last_sources.lock().unwrap() != names;
                            if !names.is_empty() && (changed || keep_names) {
                                {
                                    let v = wording::handle(&json!({"op": "sources", "names": names, "question": question}));
                                    if let Some(p) = v["phrase"].as_str().filter(|p| !p.is_empty()) {
                                        let _ = tx.send(Say::Notice(format!("That's from {p}.")));
                                    }
                                }
                            }
                            *core.last_sources.lock().unwrap() = names;
                        }
                        if !owned && !r.abstained && core.proactivity != "off" {
                            let hist: Vec<String> = history.iter().map(|(q, _)| q.clone()).collect();
                            let cites: Vec<Value> = r.citations.iter().map(|c| json!({"excerpt": c.excerpt, "source": c.source_display_name})).collect();
                            let offered = core.offered.lock().unwrap().clone();
                            {
                                let v = wording::handle(&json!({"op": "suggest", "level": core.proactivity, "question": question, "history": hist,
                                                                "answer": r.answer, "citations": cites, "offered": offered}));
                                if let (Some(say), Some(offer)) = (v["suggestion"]["say"].as_str(), v["suggestion"]["offer"].as_str()) {
                                    *core.offer.lock().unwrap() = Some(offer.to_string());
                                    core.offered.lock().unwrap().push(offer.to_string());
                                    ev.content(turn, "suggestion", json!({"say": say, "offer": offer, "level": core.proactivity}));
                                    let _ = tx.send(Say::Notice(say.to_string()));
                                }
                            }
                        }
                    }
                }
            }
        }
        drop(tx);
        (outcome, speaker.join().expect("speech thread panicked"))
    });
    if show {
        println!();
    }

    match outcome {
        Ok(o) => {
            t.insert("answerer".into(), o.meta);
        }
        Err(e) if !turn.cancel.is_cancelled() => {
            core.player.close(turn.id);
            return Err(e);
        }
        Err(_) => {}
    }
    match spoken {
        Ok(Value::Object(s)) => t.extend(s),
        Ok(_) => {}
        Err(e) if !turn.cancel.is_cancelled() => return Err(e),
        Err(_) => {}
    }
    core.player.close(turn.id);

    // Wait for the loudspeaker to finish, staying interruptible.
    while core.wait_playback && !turn.cancel.is_cancelled() && !core.player.is_drained() {
        std::thread::sleep(std::time::Duration::from_millis(10));
    }
    if let Some(a) = core.player.first_audible(turn.id) {
        t.insert("first_audible".into(), json!(ms(origin, a)));
    }

    let interrupted = turn.cancel.is_cancelled();
    let had_answer = !answer.is_empty();
    // An interrupted or failed turn is not part of the conversation.
    if !owned && !answer.is_empty() && !interrupted {
        let mut h = core.history.lock().unwrap();
        h.push((question, answer));
        let drop = h.len().saturating_sub(6);
        h.drain(..drop);
    }
    t.insert("interrupted".into(), json!(interrupted));
    if !owned && had_answer {
        let said: Vec<String> = t.get("spoken").and_then(|v| v.as_array()).into_iter().flatten().filter_map(|x| x.as_str().map(String::from)).collect();
        crate::docket::record_spoken(&said, interrupted);
    }
    ev.emit(turn.id, "turn_end", Value::Object(t.clone()));
    Ok(Value::Object(t))
}

/// A notice as it is said: normalised like an answer, or `instead` when it cannot be said faithfully.
fn spoken_notice(text: &str, instead: &str) -> String {
    let v = wording::handle(&json!({"op": "tts", "text": text, "keep_names": true}));
    v["spoken"].as_str().unwrap_or(instead).to_string()
}

/// Synthesize one utterance into the playback queue.
fn synth(core: &Core, turn: &Turn, speech: &str, keep: bool, on_first: &mut dyn FnMut()) -> anyhow::Result<()> {
    if !core.speak_replies.load(Ordering::SeqCst) {
        return Ok(());
    }
    {
        let mut voiced = core.voiced.lock().unwrap();
        voiced.push_back(speech.to_string());
        while voiced.len() > 6 {
            voiced.pop_front();
        }
    }
    let mut rs = Resampler::new(core.tts.rate(), core.player.rate);
    let mut out = Vec::new();
    let stops = core.player.stops();
    let r = core.tts.synthesize(speech, &turn.cancel, &mut |pcm| {
        if core.player.stops() != stops || !core.speak_replies.load(Ordering::SeqCst) {
            return false;
        }
        on_first();
        if let (true, Some(c)) = (keep, core.capture.as_ref()) {
            c.lock().unwrap().extend_from_slice(pcm);
        }
        out.clear();
        rs.push(pcm, &mut out);
        // Without a listener (batch mode) a full queue must not stall synthesis.
        !core.wait_playback || core.player.push(turn.id, &out)
    });
    if let Err(e) = r {
        if !turn.cancel.is_cancelled() {
            return Err(e);
        }
    }
    out.clear();
    rs.flush(&mut out);
    if core.wait_playback {
        core.player.push(turn.id, &out);
    }
    Ok(())
}

/// An approval prompt: synthesized whole, on its own cancellation, then queued as uninterruptible audio. A person talking
/// over the reply cancels the turn but not this question; "stop" flushes everything, this included, also while the
/// question is still being synthesized.
fn synth_protected(core: &Core, turn: &Turn, speech: &str, stops: u64, on_first: &mut dyn FnMut()) -> anyhow::Result<()> {
    if !core.speak_replies.load(Ordering::SeqCst) || core.player.stops() != stops {
        return Ok(()); // the question is on screen, where it is answered anyway
    }
    core.voiced.lock().unwrap().push_back(speech.to_string());
    let mut rs = Resampler::new(core.tts.rate(), core.player.rate);
    let (mut out, mut all) = (Vec::new(), Vec::new());
    let own = crate::session::Cancel::default();
    core.tts.synthesize(speech, &own, &mut |pcm| {
        out.clear();
        rs.push(pcm, &mut out);
        all.extend_from_slice(&out);
        core.player.stops() == stops
    })?;
    if core.player.stops() != stops {
        return Ok(());
    }
    out.clear();
    rs.flush(&mut out);
    all.extend_from_slice(&out);
    on_first();
    if core.wait_playback {
        core.player.push_protected(&all, stops);
        // Held until heard, but not past an explicit stop (which empties the queue).
        while core.player.protected_queued() > 0 && !turn.cancel.is_cancelled() {
            std::thread::sleep(std::time::Duration::from_millis(10));
        }
    }
    Ok(())
}

/// Two rising notes, about 140 ms.
fn chime(core: &Core, turn: &Turn) {
    let rate = core.player.rate as f32;
    let tone: Vec<f32> = [523.0f32, 784.0].iter().flat_map(|f| {
        let n = (rate * 0.07) as usize;
        (0..n).map(move |i| (i as f32 * f * std::f32::consts::TAU / rate).sin() * 0.12 * (i.min(n - i) as f32 / (rate * 0.01)).min(1.0))
    }).collect();
    core.chiming.store(true, Ordering::SeqCst);
    core.player.begin(turn.id);
    if turn.cancel.is_cancelled() {
        core.player.flush();
    }
    if core.wait_playback {
        core.player.push(turn.id, &tone);
    }
    core.player.close(turn.id);
    while core.wait_playback && !turn.cancel.is_cancelled() && !core.player.is_drained() {
        std::thread::sleep(std::time::Duration::from_millis(10));
    }
    core.chiming.store(false, Ordering::SeqCst);
}

/// Speech that began just after a reply ended and repeats its last words is the loudspeaker, not the person: three words
/// or more matching the end of what was said, with one slip allowed in five or more.
pub fn is_reply_tail<'a>(heard: &str, said: impl IntoIterator<Item = &'a String>) -> bool {
    let plain = |t: &str| words_of(t).into_iter().filter(|w| !is_figure(w)).collect::<Vec<_>>();
    let heard = plain(heard);
    let said: Vec<String> = said.into_iter().flat_map(|s| plain(s)).collect();
    let n = heard.len();
    if n < 3 || said.len() < n {
        return false;
    }
    let slips = heard.iter().zip(&said[said.len() - n..]).filter(|(a, b)| !same_word(a, b)).count();
    slips <= usize::from(n >= 5)
}

pub fn say_now(core: &Core, turn: &Turn, phrase: &str) -> anyhow::Result<()> {
    core.player.begin(turn.id);
    if turn.cancel.is_cancelled() {
        core.player.flush();
    }
    synth(core, turn, phrase, false, &mut || {})?;
    core.player.close(turn.id);
    while core.wait_playback && !turn.cancel.is_cancelled() && !core.player.is_drained() {
        std::thread::sleep(std::time::Duration::from_millis(10));
    }
    Ok(())
}

fn print_result(who: &str, r: &docket_proto::api::AskResult) {
    println!("\n{who}{}: {}", if r.abstained { " (abstained)" } else { "" }, r.answer);
    for c in &r.citations {
        let excerpt: String = c.excerpt.split_whitespace().collect::<Vec<_>>().join(" ").chars().take(160).collect();
        println!("  {}  {}\n      {excerpt}", c.label, c.source_display_name);
    }
    for w in &r.warning_codes {
        println!("  warning: {w}");
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_explicit_short_replies_choose_a_reading() {
        for (r, c) in [("Yes.", Some(Choice::First)), ("The first one.", Some(Choice::First)), ("second", Some(Choice::Second)),
                       ("No.", Some(Choice::No)), ("yes what was revenue in June", None), ("no one paid in July", None),
                       ("What was Q2 revenue?", None), ("", None)] {
            assert_eq!(spoken_choice(r), c, "{r}");
        }
    }

    #[test]
    fn the_founders_clarification_replies() {
        for (r, c) in [("None is correct.", Choice::No), ("None of them is correct", Choice::No), ("Neither.", Choice::No), ("Neither one", Choice::No),
                       ("Both are wrong.", Choice::No), ("Both are wrong", Choice::No), ("No", Choice::No), ("No.", Choice::No), ("Cancel", Choice::No),
                       ("Cancel that", Choice::No), ("That's wrong", Choice::No), ("Not correct", Choice::No), ("nope", Choice::No),
                       ("Let me repeat", Choice::Repeat), ("Let me repeat that.", Choice::Repeat), ("Let me say it again", Choice::Repeat),
                       ("First", Choice::First), ("The first one", Choice::First), ("Number one", Choice::First), ("One", Choice::First),
                       ("Second", Choice::Second), ("The second one.", Choice::Second), ("Number two", Choice::Second), ("No, the second", Choice::Second),
                       ("First or second", Choice::Unclear), ("Yes", Choice::First), ("Correct.", Choice::First)] {
            assert_eq!(spoken_choice(r), Some(c), "{r}");
        }
    }

    #[test]
    fn a_real_question_is_never_taken_for_a_reply() {
        for q in ["What is the notice period in the supplier agreement?", "No one paid in July", "How many days of paid leave do staff get?",
                  "Yes what was revenue in June", "Show me none of the pending invoices", "", "Hey what is the notice period in the supplier agreement"] {
            assert_eq!(spoken_choice(q), None, "{q}");
        }
    }

    #[test]
    fn complete_questions_are_not_unfinished() {
        for ok in ["What is the notice period in the supplier agreement ?", "what is the notice period in the supplier agreement",
                   "What was March revenue?", "None is correct.", "What is the notice period in the Suppl iers Agreement", "And April?", "yes"] {
            assert!(!looks_unfinished(ok), "{ok}");
        }
        for cut in ["What is the notice period in the", "Compare March revenue and", "what was revenue for,", "How much more than", "what is the notice period in"] {
            assert!(looks_unfinished(cut), "{cut}");
        }
    }

    #[test]
    fn a_cut_off_with_a_full_stop_is_still_unfinished() {
        for cut in ["So, can you tell me now what is the.", "So, can you tell me now what is the", "what is the?", "How much more than"] {
            assert!(looks_unfinished(cut), "{cut}");
        }
        for ok in ["What is it made of?", "What is this for?", "What is it about?", "Who are you talking to?", "And April?", "April."] {
            assert!(!looks_unfinished(ok), "{ok}");
        }
    }

    #[test]
    fn the_founders_hallucination_cannot_belong_to_two_seconds_of_audio() {
        let h = "Hi. I am Kivon and I am going to be discussing the two things that we have discussed in the";
        assert!(implausible(h, 2.6));
        assert!(!implausible("Uh and April.", 2.6));
        assert!(implausible("Thanks for watching!", 2.0));
        for (said, secs) in [("And April?", 1.2), ("What is the difference between them?", 2.5), ("What is the notice period in the supplier agreement?", 3.5),
                             ("So, I wanted to see the difference between March and April.", 6.0), ("Thank you Kivon.", 2.0)] {
            assert!(!implausible(said, secs), "{said}");
        }
    }

    #[test]
    fn only_the_end_of_a_reply_counts_as_its_echo() {
        let said = ["The notice period in the supplier agreement is thirty days.".to_string()];
        for echo in ["supplier agreement is thirty days", "agreements is thirty days"] {
            assert!(is_reply_tail(echo, &said), "{echo}");
        }
        for person in ["what is the notice period", "thirty days", "is that for the supplier too", "and the staff handbook"] {
            assert!(!is_reply_tail(person, &said), "{person}");
        }
    }

    #[test]
    fn repeat_requests_are_recognised_and_questions_are_not() {
        for yes in ["Say that again.", "Can you repeat that?", "Sorry, what did you say?", "Explain that again", "Pardon?", "Please repeat it"] {
            assert!(is_repeat_request(yes), "{yes}");
        }
        for no in ["What was the revenue again in March?", "Explain the notice period", "Say hello", "Repeat the experiment in April"] {
            assert!(!is_repeat_request(no), "{no}");
        }
    }

    #[test]
    fn doubt_inside_the_removed_wake_phrase_does_not_reach_the_command() {
        let w = |t: &str, p: f64| (t.to_string(), p);
        let words = vec![w("Hey", 0.9), w("K1,", 0.12), w("how", 0.9), w("are", 0.8), w("you", 0.9)];
        let cmd = command_words(&words, Some("Hey K1,"));
        assert_eq!(cmd.iter().map(|x| x.0.as_str()).collect::<Vec<_>>(), ["how", "are", "you"]);
        assert!(cmd.iter().all(|(_, p)| *p >= 0.5));
        // doubt inside the request itself is kept
        let words = vec![w("Hey", 0.9), w("Kivon", 0.9), w("pay", 0.2), w("now", 0.9)];
        assert!(command_words(&words, Some("Hey Kivon")).iter().any(|(_, p)| *p < 0.5));
        // no wake phrase: nothing removed
        assert_eq!(command_words(&words, None).len(), 4);
    }

    #[test]
    fn only_an_explicit_yes_accepts_an_offer() {
        for yes in ["Yes.", "Yeah, sure", "Go ahead", "Yes please", "Sure."] {
            assert!(is_acceptance(yes), "{yes}");
        }
        for no in ["No", "Yes what was revenue in June", "And April?", "Not now", ""] {
            assert!(!is_acceptance(no), "{no}");
        }
    }
}

#[cfg(test)]
mod filler_tests {
    use super::*;

    #[test]
    fn only_a_bare_filler_phrase_counts_as_a_possible_invention_from_noise() {
        for yes in ["Thank you.", "Okay.", " thanks ", "You"] {
            assert!(is_silence_filler(yes), "{yes}");
        }
        for no in ["Okay, what was March?", "Thank you, and April?", "Yes.", "No."] {
            assert!(!is_silence_filler(no), "{no}");
        }
    }
}

#[cfg(test)]
mod phrase_tests {
    #[test]
    fn a_known_invention_is_dropped_only_when_it_is_the_whole_utterance() {
        for invented in ["Thanks for watching!", "Please subscribe.", "Thank you for watching, bye.", "Subtitles by the Amara community"] {
            assert!(super::is_known_hallucination(invented), "{invented}");
        }
        for real in ["Who wrote please subscribe in the memo?", "Draft a line saying thanks for watching our demo", "Were the minutes transcribed by Priya or by the whole team yesterday?"] {
            assert!(!super::is_known_hallucination(real), "{real}");
        }
    }
}

#[cfg(test)]
mod notice_tests {
    #[test]
    fn a_notice_is_normalised_like_an_answer_before_it_is_spoken() {
        let said = super::spoken_notice("Task 3 is **waiting** for your approval.", "instead");
        assert!(!said.contains('*') && said.contains("waiting"), "{said}");
    }
}
