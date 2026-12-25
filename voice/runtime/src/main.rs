//! Docket Live voice R&D runtime. Isolated: it talks to a plain local model, not to Docket.
mod aec;
mod aecsim;
mod audio;
mod chunker;
mod decide;
mod docket;
mod dsp;
mod echo_ref;
mod engines;
mod frontend;
mod harness;
mod http;
mod kernel;
mod listening;
#[cfg(test)]
mod live_tests;
mod measure;
mod mic;
mod os_aec;
mod pipeline;
mod probe;
mod proc;
mod session;
mod settings;
mod speech_plan;
mod turn_policy;
mod vad;
mod wake;
mod wording;

use std::io::{BufRead, Write};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use crossbeam_channel::{select, unbounded, Receiver, Sender};
use serde_json::json;

use crate::frontend::{Frame, FrontEnd, Heard, Listener};
use crate::listening::{Mode, State};
use crate::pipeline::{run_turn, Confirm, Core, Input};
use crate::session::{Events, Turn};
use crate::vad::{EndpointCfg, Endpointer, Silero};

const HELP: &str = "docket-voice-rd <command> [options]
  talk     push-to-talk conversation: Enter = start/stop talking (also interrupts), x = interrupt,
           t <text> = typed question, w <wav> = send a recording, q = quit
             --hands-free            listen continuously (mic is ignored while speaking); m = mute
             --wake on|off           hands-free: stay in standby until the wake phrase (default off)
             --wake-names A,B,C      how the assistant's name may be transcribed (default kivon,kivan,keyvon,keevan,keeven,kiven)
             --sleep-after SECONDS   how long the request may take to begin after a bare wake phrase (default 8)
             --listen wake|ptt|continuous|off   starting mode (LISTENING.md); --continuous-s SECONDS (default 120, max 600)
             --muted on              start with the microphone muted\n             --speak on|off          read replies aloud (default on); the control lines speak on / speak off change it
             --state-file PATH       listening state for the desktop, replaced atomically (LISTENING.md)
             --end-silence-ms MS     quiet that proposes an end of turn (default 576); the words and turn model then decide
             --turn-model on|off     hands-free: wait for a sentence that sounds unfinished (default on)
             --keep-audio DIR        save each utterance (off by default: these are recordings of you)
             --barge-in              hands-free: allow talking over the reply (needs --aec; experimental)\n             --voice-stop on|off     without --barge-in: the wake name or \"stop\" also cuts a reply off (default off:\n                                     it still misses some; x or push-to-talk always cancels)
             --aec none|speex|webrtc   canceller for recognition; --spot-aec (default speex-linear) is the one that hears \"stop\"
  bench    timed turns with injected recordings:  --turns N | --minutes M, --interrupt-every K, --report F, WAV...
  aec-sim  simulated echo over files (no audio device): --far WAV --near WAV [--aec speex,webrtc --delay-ms 40 --echo-gain 0.4 --near-start 3 --out DIR]
  echo     play WAV on the loudspeaker, capture the microphone, compare cancellers:  --wav F [--keep DIR]
  batch    JSON cases on stdin (keys id + text or wav) -> JSON results; --audio-out DIR
  cancel-test  interrupt the real daemon at each stage: --daemon-pid N --wav F --question Q --compute-question Q --follow-up Q
  say      speak text through the normal playback path (for checking audio quality)
  devices  list microphones and speakers
  probe    for the desktop, JSON lines:  status | mic [--mic ID --speaker ID --seconds N] | speaker [--speaker ID]
  mic      live input level and speech detector:  --seconds N (default 10)  --keep DIR
 answering (default: kernel, the daemon's one conversation store; docket = legacy gateway):  --answerer kernel|docket|ollama  --conversation ID (join a named conversation; default: the session's current one, as the desktop)  --socket PATH (or DOCKET_SOCKET; never guessed)
         scope, chosen here and never by voice:  --source NAME|ID  --documents ID,ID  --folder PATH (docket answerer only)
         --proactivity off|low|balanced|high   how much KIVON may volunteer; offers only, never actions (default low)
         --control FILE             commands from another program, one per line: m = mute/unmute, x = cancel, mode ..., ptt start|end
         --stt-prompt on            give the recognizer the assistant's name as a prompt (off by default: it invents text on weak speech)
         --input-wav FILE [--echo-gain G --echo-delay-ms N --tail S] (simulated room, no device)  --partials on|off          provisional text while you speak (needs the second recognizer; never acted on)
         --confirm risky|always     show a risky transcript and wait for your approval (default risky)
         --os-echo-cancel           temporary PulseAudio/PipeWire WebRTC echo canceller, removed on exit
 audio:  --mic NAME           microphone, any part of its name (see devices)
         --speaker NAME       loudspeaker, likewise
 common: --assistant NAME  --tts supertonic|pocket|pocket-rust|pocket-7m|kokoro|kitten-mini|chatterbox-nano|chatterbox-turbo  --voice george  --rate 0.8..1.4 (kokoro, supertonic)  --llm NAME (ollama answerer; default: the configured model)
         --stt auto|ggml-*.bin|parakeet (its text is sent)   --stt-check parakeet|ggml-*.bin|off (second opinion)
         --gain 0..1  --input SUBSTR  --output SUBSTR  --log events.jsonl  --verbose";

struct Args {
    cmd: String,
    opts: std::collections::HashMap<String, String>,
    rest: Vec<String>,
}

fn parse() -> Args {
    let mut it = std::env::args().skip(1);
    let cmd = it.next().unwrap_or_default();
    let (mut opts, mut rest) = (std::collections::HashMap::new(), Vec::new());
    while let Some(a) = it.next() {
        match a.strip_prefix("--") {
            Some(k @ ("hands-free" | "barge-in" | "verbose" | "os-echo-cancel")) => {
                opts.insert(k.to_string(), String::new());
            }
            Some(k) => {
                opts.insert(k.to_string(), it.next().unwrap_or_default());
            }
            None => rest.push(a),
        }
    }
    Args { cmd, opts, rest }
}

impl Args {
    fn get<'a>(&'a self, k: &str, d: &'a str) -> &'a str {
        self.opts.get(k).map(String::as_str).unwrap_or(d)
    }
    fn has(&self, k: &str) -> bool {
        self.opts.contains_key(k)
    }
    fn num(&self, k: &str, d: f64) -> anyhow::Result<f64> {
        Ok(self.opts.get(k).map(|v| v.parse()).transpose().map_err(|_| anyhow::anyhow!("--{k} needs a number"))?.unwrap_or(d))
    }
}

/// The chosen voice, or the streaming default when it cannot start: a missing optional engine must not silence the assistant.
fn start_tts(root: &std::path::Path, args: &Args) -> anyhow::Result<engines::HttpTts> {
    let kind = args.get("tts", "pocket");
    let voice = args.get("voice", engines::default_voice(kind));
    let rate = args.num("rate", 1.0)?.clamp(0.8, 1.4) as f32;
    if rate != 1.0 && !engines::supports_rate(kind) {
        eprintln!("docket-voice-rd: {kind} has no speaking-rate setting; speaking at its normal rate");
    }
    engines::HttpTts::start(root, kind, voice, rate).or_else(|e| {
        if kind == "pocket" {
            return Err(e);
        }
        eprintln!("docket-voice-rd: {kind} did not start ({e}); using Pocket George instead");
        engines::HttpTts::start(root, "pocket", "george", 1.0)
    })
}

fn wake_names(args: &Args) -> Vec<String> {
    args.get("wake-names", "kivon,kivan,keyvon,keevan,keeven,kiven").split(',').map(str::to_string).collect()
}

/// Where `models/` lives: `VOICE_RD_ROOT`; else, in a release build, `<install prefix>/voice` next to `bin/` (no path of the build
/// machine is compiled in); a development (debug) build keeps the in-tree default.
fn root() -> PathBuf {
    if let Some(r) = std::env::var_os("VOICE_RD_ROOT") {
        return PathBuf::from(r);
    }
    if cfg!(debug_assertions) {
        return PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..");
    }
    std::env::current_exe().ok().and_then(|e| e.canonicalize().ok()).and_then(|e| e.parent()?.parent().map(|p| p.join("voice"))).unwrap_or_else(|| PathBuf::from("voice"))
}

fn load_vad(root: &std::path::Path) -> anyhow::Result<Silero> {
    let lib = std::env::var("ORT_DYLIB_PATH").unwrap_or_else(|_| {
        root.join(".venv/lib/python3.12/site-packages/onnxruntime/capi/libonnxruntime.so.1.32.0").display().to_string()
    });
    Silero::load(&lib, &root.join("models/silero_vad.onnx").display().to_string())
}

struct Active {
    turn: Arc<Turn>,
    handle: std::thread::JoinHandle<()>,
}

/// Speech that starts while a reply is being prepared or spoken cancels it only once there is this much voiced audio; a
/// shorter sound is transcribed first, so that "mm-hmm" or a cough does not throw the answer away.
const OVERLAP_VOICED_FRAMES: u32 = 20; // 32 ms each

/// A listener's noise, not a request. "yes" and "sure" are a reply when the assistant has just offered something.
fn is_acknowledgment(heard: &str, offering: bool) -> bool {
    let words: String = heard.to_lowercase().chars().map(|c| if c.is_alphanumeric() { c } else { ' ' }).collect();
    let said = words.split_whitespace().collect::<Vec<_>>().join(" ");
    if offering && matches!(said.as_str(), "yes" | "yeah" | "yep" | "sure" | "okay" | "ok") {
        return false;
    }
    // "Mm-hmm" is written many ways ("MMHM", "mhmm"); none of them is a word.
    // Every word built from m, h, u and e, with an m or h in it: "mhum", "mm hm", "hmmm", "memh".
    if said.split(' ').all(|w| w.chars().all(|c| matches!(c, 'm' | 'h' | 'u' | 'e' | 'a')) && w.matches(['m', 'h']).count() >= 2)
        || matches!(said.as_str(), "mm" | "hm") {
        return true;
    }
    matches!(said.as_str(), "" | "okay" | "ok" | "uh huh" | "uh" | "um" | "ah" | "oh" | "thank you" | "thanks"
        | "yeah" | "yes" | "yep" | "right" | "sure" | "i see" | "got it" | "alright" | "all right" | "cool" | "great" | "nice")
}

/// Quiet after speech that sends a push-to-talk request (about 1.8 s; 3 s after an unfinished phrase), and how long an
/// unused one stays open.
const PTT_END_FRAMES: u32 = 56;
const PTT_OPEN_FRAMES: u32 = 94;
/// A finished question is sent sooner (about 1.2 s).
const PTT_CLEAR_FRAMES: u32 = 38;
const PTT_GIVE_UP: Duration = Duration::from_secs(10);

const TOOK_TOO_LONG: &str = "I couldn't make that out in time. Please say it again.";

/// Audio older than this is not acted on: it was said before what is happening now.
const STALE_AUDIO: Duration = Duration::from_secs(3);
/// A hole in the audio longer than this ends whatever was being said.
const GAP: Duration = Duration::from_millis(1500);

/// What a frame's capture time says about it.
#[derive(Debug, PartialEq)]
enum Arrival {
    Fine,
    /// Captured before listening was (re)authorised, or too long ago: dropped unheard.
    Stale,
    /// Audio is missing before it: an unfinished utterance must not be joined to it.
    AfterGap,
}

fn arrival(captured: Instant, last: Option<Instant>, since: Instant, now: Instant) -> Arrival {
    if captured < since || now.saturating_duration_since(captured) > STALE_AUDIO {
        Arrival::Stale
    } else if last.is_some_and(|l| captured.saturating_duration_since(l) > GAP) {
        Arrival::AfterGap
    } else {
        Arrival::Fine
    }
}

const NEARLY_FULL: &str = "Five seconds left before this is sent.";

fn unix_ms() -> u64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_or(0, |d| d.as_millis() as u64)
}

fn heard_at(core: &Core) -> Option<u64> {
    core.events.heard.lock().unwrap().as_ref().map(|h| h.0)
}

/// How long a notice stays in the state file.
const NOTICE_FOR: Duration = Duration::from_secs(30);

/// Only one program may listen: two would both hear a request and both answer it. Held until the program ends.
fn only_instance(path: &std::path::Path) -> anyhow::Result<std::fs::File> {
    use std::os::fd::AsRawFd;
    use std::os::unix::fs::OpenOptionsExt;
    if let Some(dir) = path.parent() {
        std::fs::create_dir_all(dir)?;
    }
    let file = std::fs::OpenOptions::new().create(true).write(true).truncate(false).mode(0o600).custom_flags(libc::O_NOFOLLOW).open(path)?;
    // SAFETY: flock on a descriptor this function owns.
    anyhow::ensure!(unsafe { libc::flock(file.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) } == 0, ALREADY_RUNNING);
    Ok(file)
}

const ALREADY_RUNNING: &str = "Voice is already running: another program is listening. Stop it first.";

fn env_path(name: &str) -> Option<PathBuf> {
    std::env::var_os(name).filter(|v| !v.is_empty()).map(PathBuf::from)
}

/// Where the window looks for voice files unless told otherwise (desktop/tauri, `local::voice_file`).
fn run_file(name: &str) -> Option<PathBuf> {
    env_path("XDG_RUNTIME_DIR").map(|d| d.join("docket"))
        .or_else(|| env_path("XDG_DATA_HOME").or_else(|| env_path("HOME").map(|h| h.join(".local/share"))).map(|d| d.join("docket/run")))
        .map(|d| d.join(name))
}

/// Why the program could not start, in one line that names what to do. The window shows the last "Error" line.
fn startup_problem(error: &str) -> String {
    let e = error.to_lowercase();
    if error == ALREADY_RUNNING {
        error.to_string()
    } else if e.contains("daemon") || e.contains("docket_socket") || e.contains("agent kernel") || e.contains("connection refused") {
        "The assistant service is not answering. Restart Kivon, then start voice again.".into()
    } else if e.contains("exited during startup") || e.contains("did not become ready") || e.contains("nothing matching") || e.contains("onnx") {
        format!("A speech engine did not start ({error}). Check the voice models in Settings, Voice.")
    } else if e.contains("device") || e.contains("stream") || e.contains("alsa") {
        "The microphone or speaker could not be opened. Choose another one in Settings, Voice.".into()
    } else {
        error.to_string()
    }
}

/// What is said when a chosen device is not there.
fn fallback_notice(mic: bool, speaker: bool) -> Option<String> {
    let what = match (mic, speaker) {
        (false, false) => return None,
        (true, false) => "microphone",
        (false, true) => "speaker",
        (true, true) => "microphone and speaker",
    };
    Some(format!("Your chosen {what} is not connected, so I am using the system default."))
}

/// How long "not heard" and a failed request stay on screen. A taken request stays: the window loads it from this.
const MISSED_FOR: Duration = Duration::from_secs(8);
const FAILED_FOR: Duration = Duration::from_secs(20);

/// The quiet that sends a push-to-talk request, judged from the provisional words.
fn ptt_end_frames(preview: &str) -> u32 {
    // "What was the revenue in" is unfinished too: the hands-free wording check knows the words no sentence stops on.
    if ends_open(preview) || (!preview.trim().is_empty() && turn_policy::wording(preview) == turn_policy::Wording::Open) {
        PTT_OPEN_FRAMES
    } else if preview.trim_end().ends_with('?') && turn_policy::wording(preview) == turn_policy::Wording::Closed {
        PTT_CLEAR_FRAMES
    } else {
        PTT_END_FRAMES
    }
}

/// Speech that reached us in standby is worth a "you were not heard" only when it addressed us by name. Ordinary talk in
/// the room, and anything said while push-to-talk is working, is not a mistake of the person's.
fn near_miss(mode: Mode, said: &str, names: &[String]) -> bool {
    mode == Mode::Wake && wake::after_name(said, names).is_some()
}

/// The end of a long provisional text: the newest words are the ones being checked.
fn tail(text: String) -> String {
    let n = text.chars().count();
    if n <= 300 { text } else { text.chars().skip(n - 300).collect() }
}

/// A press that produced nothing to send: what to say about it, judged from what the microphone delivered.
fn nothing_heard(levels: &frontend::Levels) -> &'static str {
    if levels.frames > 0 && levels.peak < 1e-4 {
        "I only heard silence. Check the microphone."
    } else if levels.loudest_dbfs < -48.0 {
        "I didn't hear anything. The microphone may be very quiet."
    } else {
        pipeline::NOT_CAUGHT
    }
}

/// No sentence ends on an article or a conjunction.
fn ends_open(text: &str) -> bool {
    let last = text.trim_end_matches(|c: char| !c.is_alphanumeric()).rsplit(|c: char| !c.is_alphanumeric()).next().unwrap_or("").to_lowercase();
    matches!(last.as_str(), "the" | "a" | "an" | "and" | "or" | "but" | "my" | "our" | "if" | "because")
}

fn own_voice(core: &Core, heard: &str) -> bool {
    pipeline::is_own_voice(heard, core.voiced.lock().unwrap().iter())
}

/// Words heard over a reply that are worth cancelling it for: something was said, and it was not us.
fn meant_for_us(core: &Core, heard: &str) -> bool {
    !heard.trim().is_empty() && !pipeline::is_known_hallucination(heard) && !own_voice(core, heard)
}

/// "Stop" said over a reply means stop: silence is the answer, nothing is asked and nothing is said.
fn is_dismissal(heard: &str, names: &[String]) -> bool {
    let words: String = heard.to_lowercase().chars().map(|c| if c.is_alphanumeric() { c } else { ' ' }).collect();
    let said: Vec<&str> = words.split_whitespace().filter(|w| !matches!(*w, "hey" | "okay" | "ok" | "no" | "please") && !names.iter().any(|n| n == w)).collect();
    matches!(said.join(" ").as_str(), "stop" | "stop talking" | "stop speaking" | "stop reading" | "stopped speaking" | "stopped talking" | "stop it" | "never mind" | "nevermind" | "stop never mind" | "cancel" | "cancel that"
        | "be quiet" | "quiet" | "enough" | "that s enough" | "forget it")
}

/// ~224 ms of quiet after a short sound, checked once, only while a reply is being worked out.
const EARLY_STOP_QUIET_FRAMES: u32 = 7;
/// Two seconds at 16 kHz: a bare "stop" with its lead-in, not a sentence that happens to begin with it.
const EARLY_STOP_MAX_SAMPLES: usize = 16000 * 2;

/// What is said when a turn fails: a cause and what to do. The detail stays in the event log.
fn friendly_error(e: &str, assistant: &str) -> String {
    let e = e.to_lowercase();
    let word = |w: &str| e.split(|c: char| !c.is_alphanumeric()).any(|x| x == w);
    if e.contains("nothing is indexed") {
        format!("I don't have any indexed documents yet. Add a document in {assistant}, and I'll help you with it.")
    } else if e.contains("connect") || e.contains("no such file") || e.contains("refused the connection") || e.contains("connection refused") {
        format!("I can't reach {assistant}'s service. Restart {assistant} and try again.")
    } else if e.contains("timed out") || e.contains("did not answer in time") || e.contains("timeout") {
        "That took too long, so I stopped. Please try again.".into()
    } else if word("cap") || e.contains("call limit") {
        "The model call limit for this session is used up, so I did not ask the model.".into()
    } else if e.contains("model") && (e.contains("not available") || e.contains("not found")) {
        "The local model is not available. Check that the model server is running.".into()
    } else {
        "Something went wrong with that request. Please try again.".into()
    }
}

fn start_turn(core: &Arc<Core>, input: Input) -> Active {
    let turn = core.events.new_turn();
    core.events.utterance_accepted();
    core.events.begin_turn(turn.id);
    core.events.fault.lock().unwrap().take_if(|f| f.0 == "turn_failed");
    let (c, t) = (core.clone(), turn.clone());
    let handle = std::thread::spawn(move || {
        let ran = run_turn(&c, &t, input, true);
        c.events.finish_turn(&t);
        if let Err(e) = ran {
            if !t.cancel.is_cancelled() {
                c.player.flush();
                c.events.emit(t.id, "error", json!(e.to_string()));
                eprintln!("\nturn failed: {e}");
                let spoken = friendly_error(&e.to_string(), &c.assistant);
                *c.events.fault.lock().unwrap() = Some(("turn_failed", spoken.clone()));
                // Never leave the user in silence, and never read an internal error aloud.
                let _ = pipeline::say_now(&c, &t, &spoken);
            }
        }
    });
    Active { turn, handle }
}

/// Stop the reply now: no more events or audio from it are accepted, queued audio is dropped, requests are closed.
fn interrupt(core: &Core, active: &mut Option<Active>) {
    let Some(a) = active.take() else { return };
    if a.handle.is_finished() {
        let _ = a.handle.join();
        return;
    }
    let at = Instant::now();
    core.events.cancel_turn(&a.turn);
    core.events.interrupted();
    core.player.flush();
    // The control loop never waits on a worker that does not come back: its output is already refused as stale.
    let give_up = at + Duration::from_millis(500);
    while !a.handle.is_finished() && Instant::now() < give_up {
        std::thread::sleep(Duration::from_millis(2));
    }
    if a.handle.is_finished() {
        let _ = a.handle.join();
    }
    let stopped = at.elapsed().as_secs_f64() * 1e3;
    core.events.emit(a.turn.id, "interrupted", json!({"workers_stopped_ms": stopped,
        "silence_ms": core.player.flush_latency().map(|d| d.as_secs_f64() * 1e3)}));
    println!("\n[interrupted]");
}

/// Record what the microphone delivered for this utterance.
fn heard(core: &Core, keep: &Option<String>, n: u32, audio: &[f32], levels: &frontend::Levels) {
    core.cut_off.store(levels.truncated, Ordering::SeqCst);
    core.events.emit(0, "utterance_audio", levels.json());
    if levels.loudest_dbfs < -48.0 {
        println!("(your voice is very quiet: {:.0} dBFS; recognition may suffer)", levels.loudest_dbfs);
    }
    if let Some(d) = keep {
        let _ = std::fs::write(format!("{d}/utterance_{n:03}.wav"), dsp::wav_bytes(audio, 16000));
    }
}

fn talk(args: &Args, core: Arc<Core>, frames: Receiver<Frame>, cmds: Receiver<String>,
        reset_vad: &AtomicBool, turns: Option<Arc<dyn decide::TurnEnd>>) -> anyhow::Result<()> {
    let hands_free = args.has("hands-free");
    let barge = hands_free && args.has("barge-in");
    anyhow::ensure!(!barge || args.get("aec", "none") != "none", "--barge-in needs --aec speex or webrtc");
    // The quiet that proposes an end of turn; whether the turn is committed then is decided from the words and the turn model.
    let propose = (args.num("end-silence-ms", (turn_policy::PROPOSE_END_FRAMES * turn_policy::FRAME_MS) as f64)? / turn_policy::FRAME_MS as f64).round().max(8.0) as u32;
    let listen = move |active: bool| EndpointCfg { end_frames: propose, ..if active { EndpointCfg::BARGE_IN } else { EndpointCfg::LISTEN } };
    let fresh = move |cfg: EndpointCfg| Listener::new(Endpointer::new(EndpointCfg { end_frames: propose, ..cfg }), false);
    let mut ear: Option<Listener> = hands_free.then(|| fresh(EndpointCfg::LISTEN));
    let mut active: Option<Active> = None;
    // Set while speech overlaps a reply and it is not yet known whether it is an interruption: voiced frames so far.
    let mut overlap: Option<u32> = None;
    // The utterance being collected began over a reply (whether or not the reply has been cancelled since).
    let mut over_reply = false;
    let mut quiet_since = Instant::now();
    let mut ptt_held = false;
    let mut echo_was_ok = true;
    let keep = args.opts.get("keep-audio").cloned();
    if let Some(d) = &keep {
        std::fs::create_dir_all(d)?;
    }
    // `--muted on`: started again by the window while muted. Applied before any frame is looked at.
    let (mut muted, mut heard_count) = (args.get("muted", "off") == "on", 0u32);
    // What was on screen when speech was handed over, kept until the final words replace it (and `heard` as it then was).
    let mut sent_words: Option<(String, Option<u64>)> = None;
    let mut failed_since: Option<Instant> = None;
    // Provisional text while the person is still speaking (see `preview`). Never submitted, never acted on.
    let partials = hands_free && args.get("partials", "off") == "on" && core.checker.is_some();
    let stream = if partials && args.get("stream-stt", "auto") != "off" {
        engines::StreamServer::start(&core.root).unwrap_or_else(|e| { eprintln!("streaming previews unavailable ({e}); re-decoding instead"); None })
    } else {
        None
    };
    let preview = Preview { stream: stream.map(Arc::new), ..Default::default() };
    // Recognition and the turn model run off this loop; what they find comes back here and is used only if still wanted.
    let (done_tx, done_rx) = crossbeam_channel::unbounded::<decide::Done>();
    let mut jobs = decide::Jobs::new(done_tx);
    let mut held: Option<(Vec<f32>, Instant)> = None;
    // How long, from the last voiced sound, a held sentence waits for the speaker to go on (turn_policy::extra_wait_ms).
    let mut held_wait = Duration::from_millis(2700);
    // The held utterance is only the wake phrase: if nothing follows, say that we are listening.
    let mut held_bare = false;
    let (mut shown, mut win_db, mut win_p, mut status) = (Instant::now(), -90.0f64, 0.0f32, "");
    // Standby: each utterance goes to the local CPU recognizer only and is dropped unless it starts with the wake phrase.
    let listen_flag = args.opts.get("listen").map(String::as_str);
    let wake = (hands_free && (args.get("wake", "off") == "on" || listen_flag.is_some()))
        .then(|| wake_names(args));
    anyhow::ensure!(wake.is_none() || core.checker.is_some(), "--wake on and --listen need the second recognizer (--stt-check)");
    let continuous_s = args.num("continuous-s", listening::CONTINUOUS_DEFAULT_S as f64)?;
    let mut mode = match listen_flag {
        Some("ptt") => Mode::Ptt,
        Some("continuous") => Mode::Wake.command(&format!("mode continuous {}", continuous_s as u64), Instant::now()).expect("a number of seconds"),
        Some("wake") => Mode::Wake,
        Some("off") => Mode::Off,
        Some(other) => anyhow::bail!("--listen is wake, ptt, continuous or off, not {other}"),
        None if wake.is_some() => Mode::Wake,
        // Development only (`--wake off`, the default of the measurement tools): every utterance is a request.
        None => Mode::Continuous { until: None, back: listening::Base::Wake },
    };
    if muted {
        ear = None;
    }
    let activation = Duration::from_secs_f64(args.num("sleep-after", listening::ACTIVATION.as_secs_f64())?);
    // The next thing said is a request without the wake phrase: after a bare wake phrase or a name interruption (bounded).
    let mut activated_until: Option<Instant> = None;
    // The assistant has asked something: a short matching answer is taken without the wake phrase (bounded).
    let mut reply_until: Option<Instant> = None;
    // Latched when an utterance starts: it began while activated, or while a short answer was awaited.
    let (mut taken, mut answering) = (false, false);
    let mut after_reply = false;
    // Push-to-talk is being held.
    let mut ptt: Option<Listener> = None;
    // When it was opened: with nothing said, it closes again by itself.
    let mut ptt_since = Instant::now();
    let mut cancelled_until: Option<Instant> = None;
    // Audio captured before this is from before the last change to what may be heard.
    let mut listen_since = Instant::now();
    let mut last_captured: Option<Instant> = None;
    let mut publisher = listening::Publisher::new(args.opts.get("state-file").map(String::as_str));
    // Residual (echo-cancelled) activity during a reply: recognise as soon as a sound ends, not only on the clock.
    let (mut spot_voiced, mut spot_quiet) = (0u32, 0u32);
    let mut spot_due = false;
    if mode == Mode::Wake && wake.is_some() {
        println!("STANDBY: say the wake phrase.");
    }
    if mode == Mode::Ptt {
        println!("Push-to-talk: type \"ptt start\", speak, then \"ptt end\" (or use the desktop control).");
    }
    println!("Ready. {}", if mode == Mode::Ptt { "x = interrupt, m = mute, q = quit." } else if hands_free { "Just speak. m = mute, x = interrupt, q = quit." } else { "Press Enter to talk, Enter again to send, q = quit." });
    // Without talk-over the microphone is not listened to while we speak, except by this: it hears only the wake name or
    // "stop", so that a reply can always be cut off by voice.
    let spot_names = wake_names(args);
    let mut heard_over: std::collections::VecDeque<f32> = Default::default();
    let mut heard_over2: std::collections::VecDeque<f32> = Default::default();
    let (mut heard_new, spotting) = (0usize, hands_free && !barge && args.get("voice-stop", "off") == "on" && core.checker.is_some());
    if spotting {
        println!("While I am speaking, say my name or \"stop\" to cut me off.");
    }
    // When the microphone last delivered a frame, its level, and since when it has delivered nothing but digital silence.
    let (mut frame_at, mut frame_db, mut silent_since): (Option<Instant>, f64, Option<Instant>) = (None, -90.0, None);
    if barge {
        println!("Barge-in is experimental: it has not been validated with a person talking over real loudspeakers.");
    }
    loop {
        let now = Instant::now();
        if active.as_ref().is_some_and(|a| a.handle.is_finished()) {
            let _ = active.take().unwrap().handle.join();
            // A question was asked or something offered: the answer may come without the wake phrase, for a while.
            let asked = core.awaiting.lock().unwrap().is_some() || core.offer.lock().unwrap().is_some();
            reply_until = asked.then(|| Instant::now() + listening::REPLY_WINDOW);
            // "Which month?" is answered without saying the name again. Not in push-to-talk, where nothing opens by itself.
            if core.clarifying.swap(false, Ordering::SeqCst) && mode == Mode::Wake {
                activated_until = Some(Instant::now() + listening::REPLY_WINDOW);
            }
        }
        let awaited = jobs.utterance.as_ref().is_some_and(|j| j.data.awake);
        if jobs.expired(now) {
            // Fail closed: an utterance that could not be checked is not sent anywhere.
            core.events.emit(0, "endpoint", json!({"reason": "recognition_timeout"}));
            core.player.duck(false);
            overlap = None;
            // Said, so that the person knows to say it again. Speech that was not for us stays unanswered.
            if awaited && active.is_none() && !muted {
                core.events.say_on_screen(TOOK_TOO_LONG);
                active = Some(start_turn(&core, Input::Phrase(TOOK_TOO_LONG)));
            }
        }
        if let Some(next) = mode.expired(now) {
            mode = next;
            jobs.drop_all();
            (held, activated_until, taken) = (None, None, false);
            ear = (hands_free && !muted).then(|| fresh(EndpointCfg::LISTEN));
            core.events.emit(0, "continuous_ended", json!({"why": "time limit"}));
            println!("\nContinuous conversation ended.");
        }
        if core.sleep.load(Ordering::SeqCst) && active.is_none() {
            core.sleep.store(false, Ordering::SeqCst);
            jobs.drop_all();
            mode = mode.ended();
            (activated_until, reply_until, held) = (None, None, None);
            *core.awaiting.lock().unwrap() = None;
            core.events.emit(0, "standby", json!({"asked": true}));
            println!("\nSTANDBY: say the wake phrase.");
        }
        if active.is_none() && core.deafen.swap(false, Ordering::SeqCst) {
            jobs.drop_all();
            mode = Mode::Off;
            (held, activated_until, reply_until, ptt, ear, taken) = (None, None, None, None, None, false);
            *core.awaiting.lock().unwrap() = None;
            core.events.emit(0, "mode", json!({"mode": mode.name(), "asked": true}));
            println!("\nListening mode: off");
        }
        core.push_to_talk.store(mode == Mode::Ptt, Ordering::SeqCst);
        let continuous = matches!(mode, Mode::Continuous { .. });
        if activated_until.is_some_and(|t| now >= t) && !ear.as_ref().is_some_and(|l| l.end.speaking) && held.is_none() {
            activated_until = None;
            core.events.emit(0, "standby", json!({"asked": false}));
        }
        let open = continuous || jobs.utterance.as_ref().is_some_and(|j| j.data.awake) || activated_until.is_some() || (held.is_some() && !held_bare) || (held.is_some() && held_bare);
        {
            let state = if muted || mode == Mode::Off {
                State::Disabled
            } else if cancelled_until.is_some_and(|t| now < t) {
                State::Cancelled
            } else if ptt.is_some() {
                State::Activated
            } else if core.player.queued() > 0 {
                State::Speaking
            } else if active.is_some() || jobs.utterance.as_ref().is_some_and(|j| j.data.awake) {
                State::Processing
            } else if mode != Mode::Ptt && (open || reply_until.is_some_and(|t| now < t)) {
                State::Activated
            } else {
                State::Standby
            };
            if core.events.fault.lock().unwrap().as_ref().is_some_and(|f| f.0 == "turn_failed") {
                if failed_since.get_or_insert(now).elapsed() > FAILED_FOR {
                    core.events.fault.lock().unwrap().take_if(|f| f.0 == "turn_failed");
                }
            } else {
                failed_since = None;
            }
            // Gone once the final words are in, or nothing is left that could produce them.
            if sent_words.as_ref().is_some_and(|(_, before)| *before != heard_at(&core) || (active.is_none() && jobs.utterance.is_none() && held.is_none())) {
                sent_words = None;
            }
            let capture = frame_at.is_some_and(|t| now.duration_since(t) < Duration::from_millis(600));
            // Never "listening" without audio arriving.
            let state = if state == State::Activated && !capture { State::Standby } else { state };
            // Heard at all: not muted or off, and in push-to-talk only while it is held.
            let listening = !muted && mode != Mode::Off && (mode != Mode::Ptt || ptt.is_some());
            let fault = core.events.fault.lock().unwrap().clone().or_else(|| {
                silent_since.filter(|t| listening && capture && now.duration_since(*t) > Duration::from_secs(3))
                    .map(|_| ("silent", "The microphone is delivering only silence. It may be muted, or the wrong one is selected.".to_string()))
            });
            let recognising = core.events.transcribing.load(Ordering::SeqCst) || jobs.utterance.as_ref().is_some_and(|j| j.data.awake);
            let speaking_now = ptt.as_ref().is_some_and(|l| l.end.speaking) || ((open || taken) && ear.as_ref().is_some_and(|l| l.end.speaking));
            let output = core.player.level();
            publisher.telemetry = listening::Telemetry {
                capture,
                ptt: ptt.is_some(),
                muted,
                level_db: (capture && listening).then(|| frame_db.round() as i32),
                output_db: (output > 0.001).then(|| (20.0 * output.log10()).round() as i32),
                phase: if recognising { Some("transcribing") } else if listening && capture && speaking_now { Some("speech") } else { None },
                fault,
                heard: core.events.heard.lock().unwrap().clone().filter(|(at, outcome, _)| *outcome == "taken" || unix_ms().saturating_sub(*at) < MISSED_FOR.as_millis() as u64),
                partial: (ptt.is_some() || open || taken).then(|| preview.text()).filter(|t| !t.is_empty())
                    .or_else(|| sent_words.as_ref().map(|(t, _)| t.clone()).filter(|t| !t.is_empty())).map(tail),
                asking: core.awaiting.lock().unwrap().as_ref().map(|p| (p.proposed.clone(), p.alternative.clone())),
                notice: core.events.notice.lock().unwrap().as_ref().filter(|(at, _)| at.elapsed() < NOTICE_FOR).map(|(_, text)| text.clone()),
            };
            let changed = publisher.set(state, mode);
            // A microphone whose state cannot be shown is turned off rather than left listening unseen.
            if publisher.broken() && mode != Mode::Off {
                eprintln!("\nThe listening state cannot be published, so listening is off.");
                jobs.drop_all();
                mode = Mode::Off;
                (held, activated_until, reply_until, ptt, ear, taken) = (None, None, None, None, None, false);
                core.events.emit(0, "mode", json!({"mode": mode.name(), "why": "state cannot be published"}));
            }
            if changed {
                core.events.emit(0, "listening_state", json!({"state": state.name(), "mode": mode.name()}));
            }
        }
        // "Stop", the cancel key, or the desktop's cancel: the running turn is cancelled and nothing more is heard from it.
        macro_rules! cancel {
            () => {{
                let was = active.is_some() || core.player.queued() > 0 || jobs.utterance.as_ref().is_some_and(|j| j.data.awake);
                jobs.drop_all();
                if was && publisher.set(State::Interrupting, mode) {
                    core.events.emit(0, "listening_state", json!({"state": "interrupting", "mode": mode.name()}));
                }
                interrupt(&core, &mut active);
                core.player.flush_all();
                if was {
                    cancelled_until = Some(Instant::now() + Duration::from_secs(1));
                }
            }};
        }
        select! {
            default(Duration::from_millis(250)) => continue,
            recv(cmds) -> c => {
                let Ok(c) = c else { break };
                let mut waiting = core.awaiting.lock().unwrap().take();
                // A change of what is listened to, or of what would be asked about, withdraws the question.
                let withdraws = matches!(c.trim(), "m" | "x") || c.trim().starts_with("mode ");
                if let Some(p) = waiting.take_if(|p| !p.current(&core) || (withdraws && c.trim() != "x")) {
                    core.events.emit(0, "transcript_decision", json!({"original": p.original, "how": "withdrawn"}));
                }
                if let Some(p) = waiting {
                    let c = c.trim();
                    let meta = p.heard.clone();
                    let chosen = match c {
                        "" | "1" => Some((p.proposed.clone(), "confirmed")),
                        "2" => p.alternative.clone().map(|a| (a, "second reading")),
                        _ => c.strip_prefix("e ").map(|t| (t.to_string(), "edited")),
                    };
                    match (chosen, c) {
                        (Some((question, how)), _) => {
                            core.events.emit(0, "transcript_decision", json!({"original": p.original, "sent": question, "how": how}));
                            interrupt(&core, &mut active);
                            active = Some(start_turn(&core, Input::Confirmed(question, meta)));
                            continue;
                        }
                        (None, "x") => {
                            interrupt(&core, &mut active);
                            core.events.emit(0, "transcript_decision", json!({"original": p.original, "how": "discarded"}));
                            println!("Discarded.");
                            continue;
                        }
                        // Other keys keep the question waiting and do what they normally do.
                        _ => *core.awaiting.lock().unwrap() = Some(p),
                    }
                }
                if hands_free {
                    if let Some(next) = mode.command(c.trim(), Instant::now()) {
                        // Deactivation is immediate: whatever was half-heard is dropped.
                        jobs.drop_all();
                        listen_since = Instant::now();
                        mode = next;
                        (held, activated_until, reply_until, ptt, taken) = (None, None, None, None, false);
                        if mode == Mode::Off {
                            cancel!();
                        }
                        ear = (!muted && mode != Mode::Off).then(|| fresh(EndpointCfg::LISTEN));
                        core.events.emit(0, "mode", json!({"mode": mode.name(), "remaining_s": mode.remaining_s(Instant::now())}));
                        println!("\nListening mode: {}", mode.name());
                        continue;
                    }
                }
                match c.trim() {
                    "q" => break,
                    start @ ("ptt start" | "ptt hold") if !muted && mode != Mode::Off => {
                        // Held down: only letting go sends it, or the length limit.
                        ptt_held = start == "ptt hold";
                        cancel!();
                        cancelled_until = None;
                        listen_since = Instant::now();
                        (held, activated_until, reply_until) = (None, None, None);
                        reset_vad.store(true, Ordering::Relaxed);
                        ptt = Some(Listener::new(Endpointer::new(EndpointCfg { end_frames: if ptt_held { u32::MAX } else { PTT_END_FRAMES }, ..EndpointCfg::LISTEN }), true));
                        ptt_since = Instant::now();
                        preview.reset();
                        core.events.emit(0, "ptt", json!({"down": true}));
                    }
                    "ptt end" => {
                        if let Some(mut l) = ptt.take() {
                            core.events.emit(0, "ptt", json!({"down": false}));
                            let levels = l.levels;
                            sent_words = Some((preview.text(), heard_at(&core)));
                            preview.reset();
                            // Pressing Send gets the same second chance for quiet speech as waiting does.
                            let said = l.take().or_else(|| {
                                let quiet = (levels.loudest_dbfs > -48.0).then(|| l.take_anyway()).flatten();
                                core.doubtful.store(quiet.is_some(), Ordering::SeqCst);
                                quiet
                            });
                            match said {
                                Some((a, t)) => {
                                    heard_count += 1;
                                    heard(&core, &keep, heard_count, &a, &levels);
                                    core.events.stamp_at(session::Stage::SpeechEnd, t);
                                    core.events.stamp(session::Stage::EndpointDecided);
                                    core.pressed.store(true, Ordering::SeqCst);
                                    active = Some(start_turn(&core, Input::Audio(a, t)));
                                }
                                None => {
                                    core.events.note_heard("no_speech", "");
                                    core.events.emit(0, "no_speech", levels.json());
                                    active = Some(start_turn(&core, Input::Phrase(nothing_heard(&levels))));
                                }
                            }
                            ear = hands_free.then(|| fresh(EndpointCfg::LISTEN));
                        }
                    }
                    "speak on" | "speak off" => {
                        let on = c.trim() == "speak on";
                        core.speak_replies.store(on, Ordering::SeqCst);
                        if !on {
                            core.player.flush_all();
                        }
                        core.events.emit(0, "speak_replies", json!({"on": on}));
                    }
                    "x" => { held = None; ptt = None; activated_until = None; reply_until = None; cancel!(); ear = hands_free.then(|| fresh(EndpointCfg::LISTEN)); }
                    "m" => {
                        // Muting drops whatever was half-heard; nothing recorded while muted is ever used.
                        muted = !muted;
                        listen_since = Instant::now();
                        jobs.drop_all();
                        (overlap, over_reply) = (None, false);
                        core.player.duck(false);
                        (held, ptt, activated_until, reply_until, taken) = (None, None, None, None, false);
                        ear = (hands_free && !muted).then(|| fresh(EndpointCfg::LISTEN));
                        core.events.emit(0, "microphone", json!({"muted": muted}));
                        println!("\n{}", if muted { "MICROPHONE MUTED (m to unmute)" } else { "Microphone on" });
                    }
                    "" if !hands_free && muted => println!("MICROPHONE MUTED (m to unmute)"),
                    "" if !hands_free => {
                        if let Some(mut l) = ear.take() {
                            let levels = l.levels;
                            println!();
                            match l.take() {
                                Some((a, t)) => {
                                    heard_count += 1;
                                    heard(&core, &keep, heard_count, &a, &levels);
                                    active = Some(start_turn(&core, Input::Audio(a, t)));
                                }
                                None => {
                                    core.events.emit(0, "no_speech", levels.json());
                                    println!("No speech detected: {}", levels.explain());
                                }
                            }
                        } else {
                            interrupt(&core, &mut active);
                            println!("Listening... (Enter to send)");
                            reset_vad.store(true, Ordering::Relaxed);
                            ear = Some(Listener::new(Endpointer::new(EndpointCfg::LISTEN), true));
                        }
                    }
                    s if s.starts_with("w ") => {
                        // A recording, handled exactly like speech (confirmation included).
                        match dsp::read_wav(&s[2..], 16000).and_then(|a| Ok(measure::trim(&a))) {
                            Ok(a) => { interrupt(&core, &mut active); active = Some(start_turn(&core, Input::Audio(a, Instant::now()))); }
                            Err(e) => println!("cannot use {}: {e}", &s[2..]),
                        }
                    }
                    s if s.starts_with("t ") => {
                        jobs.drop_all();
                        interrupt(&core, &mut active);
                        ear = hands_free.then(|| fresh(EndpointCfg::LISTEN));
                        active = Some(start_turn(&core, Input::Text(s[2..].to_string())));
                    }
                    _ => println!("Enter = talk, x = interrupt, t <text> = typed question, q = quit"),
                }
            }
            recv(done_rx) -> d => {
                let Ok(d) = d else { continue };
                let Some(accepted) = jobs.accept(d) else { continue };
                // A reading about one reply never acts on a later one.
                let running = active.as_ref().map(|a| a.turn.id);
                let other_turn = |turn: Option<u64>| running.is_some() && running != turn;
                match accepted {
                    decide::Accepted::Spot(spot, found) => {
                        let Some((text, kind, window)) = found.filter(|_| !other_turn(spot.turn)) else {
                            // Sound that ended while this reading was out is read now: the reply may be over before the next frame
                            // would have asked for it, and the word would be lost.
                            if std::mem::take(&mut spot_due) && jobs.spot.is_none() {
                                heard_new = 0;
                                let windows = [heard_over.iter().copied().collect(), heard_over2.iter().copied().collect()];
                                jobs.spot(&core, &spot_names, windows, running, Instant::now(), true);
                            }
                            continue;
                        };
                        core.events.emit(0, "voice_interrupt", json!({"heard": text, "by": format!("{kind:?}")}));
                        if kind == wake::Interrupt::Stop {
                            cancel!();
                        } else {
                            interrupt(&core, &mut active);
                            core.player.flush_all();
                        }
                        jobs.drop_all();
                        heard_over.clear();
                        heard_over2.clear();
                        // After "stop", stay deaf a moment so that the rest of the word is not taken as a request;
                        // after the name, listen at once.
                        quiet_since = match kind {
                            wake::Interrupt::Name => Instant::now() - Duration::from_millis(300),
                            wake::Interrupt::Stop => Instant::now() + Duration::from_millis(400),
                        };
                        (held, reply_until, activated_until) = (None, None, None);
                        let mut next = fresh(EndpointCfg::LISTEN);
                        if kind == wake::Interrupt::Name && mode != Mode::Ptt {
                            activated_until = Some(Instant::now() + activation);
                            taken = true;
                            core.events.emit(0, "wake", json!({"request_follows": true, "over_reply": true}));
                            next.continue_from(window, spot.captured);
                            core.named_interrupt.store(true, Ordering::SeqCst);
                        }
                        ear = Some(next);
                    }
                    decide::Accepted::Overlap(turn, said) => {
                        if overlap.is_none() || other_turn(turn) {
                            continue;
                        }
                        // Without a second recogniser there are no words to compare, so sustained sound has to be enough.
                        if said.as_deref().is_some_and(|s| !meant_for_us(&core, s)) {
                            overlap = Some(0); // listen on: the person may start over our own voice
                            // Keep only the last second and a half, so our words do not end up in front of theirs.
                            if let Some(l) = ear.as_mut() {
                                l.forget_before(16000 * 3 / 2);
                            }
                            preview.reset();
                        } else {
                            overlap = None;
                            core.events.emit(0, "barge_in", json!({"why": "sustained speech"}));
                            interrupt(&core, &mut active);
                        }
                    }
                    decide::Accepted::Early(turn, said, ms) => {
                        if other_turn(turn) || !is_dismissal(&said, &core.wake_names) || own_voice(&core, &said) {
                            continue;
                        }
                        (overlap, over_reply, held) = (None, false, None);
                        jobs.drop_all();
                        preview.reset();
                        core.hearing.store(false, Ordering::SeqCst);
                        core.events.emit(0, "stopped", json!({"text": said, "why": "early", "recognise_ms": ms}));
                        interrupt(&core, &mut active);
                        ear = hands_free.then(|| fresh(EndpointCfg::LISTEN));
                    }
                    decide::Accepted::Utterance(u, r) => {
                        let decide::Utterance { before, piece, t, levels, awake, mut over_reply, overlapped, answering: answered,
                                                shown_open, quiet_frames, names, after_reply, .. } = u;
                        // What was being held stays held when the latest piece turns out to be nothing.
                        macro_rules! put_back {
                            () => {
                                if !before.is_empty() {
                                    held = Some((before, t));
                                    held_bare = false;
                                }
                            };
                        }
                        let busy = active.as_ref().is_some_and(|a| !a.handle.is_finished()) || core.player.queued() > 0;
                        if !awake {
                            let said = r.said.as_deref().unwrap_or("");
                            // Three things reach us from standby: "stop" while we are busy, the answer to our own question, and
                            // the wake phrase. Everything else is dropped here; its words are not logged.
                            // "Hey Kivon, never mind" is a dismissal too, however the name was written.
                            let dismissal = is_dismissal(said, &core.spot_names)
                                || wake::parse(said, &names).is_some_and(|w| is_dismissal(&w.command, &core.spot_names));
                            if busy && dismissal && !own_voice(&core, said) {
                                core.events.emit(0, "stopped", json!({"text": said}));
                                (overlap, held) = (None, None);
                                cancel!();
                                continue;
                            }
                            let answer = answered && (pipeline::spoken_choice(said).is_some() || pipeline::is_acceptance(said));
                            if !answer {
                                let follows = (mode == Mode::Wake).then(|| wake::wake(said, &names)).flatten();
                                if follows.is_none() {
                                    core.events.speech_dropped();
                                    if near_miss(mode, said, &names) {
                                        core.events.note_heard("not_addressed", "");
                                    }
                                    core.events.emit(0, "ignored", json!({"why": "standby", "seconds": piece.len() as f64 / 16000.0}));
                                    if std::env::var_os("DOCKET_VOICE_DEBUG").is_some() {
                                        eprintln!("ignored in standby: {said:?}");
                                    }
                                    put_back!();
                                    continue;
                                }
                                core.sleep.store(false, Ordering::SeqCst);
                                core.events.emit(0, "wake", json!({"request_follows": follows}));
                                println!("\nAWAKE");
                                if busy {
                                    core.events.emit(0, "barge_in", json!({"why": "a request", "heard": said}));
                                    interrupt(&core, &mut active);
                                }
                                over_reply = busy;
                            }
                        }
                        let said = over_reply.then_some(r.said).flatten();
                        if overlapped {
                            // A short sound over a reply: decide from its words whether it was meant for us.
                            let offering = core.offer.lock().unwrap().is_some();
                            let own = said.as_deref().is_some_and(|s| own_voice(&core, s));
                            if own || said.as_deref().is_some_and(|s| is_acknowledgment(s, offering) || pipeline::is_known_hallucination(s)) {
                                core.player.duck(false);
                                core.events.emit(0, "overlap_ignored", json!({"text": said, "why": if own { "own voice" } else { "not a request" }}));
                                put_back!();
                                continue;
                            }
                            core.events.emit(0, "barge_in", json!({"why": "a request", "heard": said}));
                            interrupt(&core, &mut active);
                        }
                        // "Stop" over a reply: the reply stops and nothing further is said.
                        if said.as_deref().is_some_and(|s| is_dismissal(s, &core.spot_names)) {
                            core.events.emit(0, "stopped", json!({"text": said}));
                            held = None;
                            activated_until = None;
                            cancel!();
                            continue;
                        }
                        let mut a = before;
                        a.extend(piece);
                        held_bare = false;
                        // The speaker has already gone on: what they are saying now belongs to the same request.
                        if ear.as_ref().is_some_and(|l| l.end.speaking) {
                            held_wait = Duration::from_millis(quiet_frames as u64 * 32 + 1200);
                            held = Some((a, t));
                            continue;
                        }
                        // The end of our own reply, picked up as it died away. An answer to a question is never dropped.
                        if after_reply && !answered && r.words.as_ref().is_some_and(|(w, _)| pipeline::is_reply_tail(w, core.voiced.lock().unwrap().iter())) {
                            core.events.emit(0, "overlap_ignored", json!({"why": "own voice"}));
                            continue;
                        }
                        // End of turn: the words and the turn model decide whether to commit now or wait a bounded while.
                        if let Some((words, other)) = r.words {
                            let parsed = wake::parse(&words, &core.wake_names);
                            // Only the wake phrase so far: the request may follow after a breath.
                            if parsed.as_ref().is_some_and(|w| w.command.is_empty()) {
                                (held_bare, held_wait) = (true, Duration::from_millis(quiet_frames as u64 * 32 + 1200));
                                held = Some((a, t));
                                continue;
                            }
                            let request = parsed.map(|w| w.command).unwrap_or(words);
                            let complete = r.complete;
                            let second = wake::parse(&other, &core.wake_names).map(|w| w.command).unwrap_or(other);
                            let mut wording = turn_policy::wording(&request);
                            if !second.trim().is_empty() {
                                wording = wording.max(turn_policy::wording(&second));
                            }
                            let question = request.trim_end().ends_with('?') && (second.trim().is_empty() || second.trim_end().ends_with('?'));
                            // The provisional text ended on a word no sentence ends with and the full reading lost it.
                            if wording == turn_policy::Wording::Closed && shown_open && !question {
                                wording = turn_policy::Wording::Ambiguous;
                            }
                            // Nothing was recognised: that is for the recognisers to report, not a reason to wait.
                            let extra = if request.trim().is_empty() { 0 } else { turn_policy::extra_wait_ms(wording, question, complete) };
                            core.events.emit(0, "endpoint", json!({"reason": if extra == 0 { "complete" } else { "hold" }, "complete": complete,
                                "wording": format!("{wording:?}"), "extra_ms": extra, "quiet_ms": quiet_frames * turn_policy::FRAME_MS}));
                            if extra > 0 {
                                held_wait = Duration::from_millis(quiet_frames as u64 * turn_policy::FRAME_MS as u64 + extra);
                                core.events.emit(0, "utterance_held", json!({"complete": complete, "wait_ms": held_wait.as_millis() as u64}));
                                print!(" ... go on");
                                let _ = std::io::stdout().flush();
                                held = Some((a, t));
                                continue;
                            }
                        }
                        heard_count += 1;
                        println!();
                        heard(&core, &keep, heard_count, &a, &levels);
                        interrupt(&core, &mut active);
                        active = Some(start_turn(&core, Input::Audio(a, t)));
                        // One request per activation: back to standby unless continuous conversation is on.
                        (activated_until, reply_until, answering) = (None, None, false);
                        if wake.is_some() && !continuous {
                            core.events.emit(0, "standby", json!({"asked": false}));
                        }
                    }
                }
            }
            recv(frames) -> f => {
                let Ok(f) = f else { anyhow::bail!("microphone stream stopped") };
                frame_at = Some(Instant::now());
                frame_db = dsp::dbfs(&f.pcm);
                silent_since = (frame_db < -89.0).then(|| silent_since.unwrap_or_else(Instant::now));
                if muted || mode == Mode::Off {
                    continue;
                }
                match arrival(f.captured, last_captured.replace(f.captured), listen_since, Instant::now()) {
                    Arrival::Fine => {}
                    Arrival::Stale => continue,
                    Arrival::AfterGap => {
                        let mid = ptt.as_ref().or(ear.as_ref()).is_some_and(|l| l.end.speaking) || held.is_some();
                        jobs.drop_all();
                        (held, overlap, over_reply, taken) = (None, None, false, false);
                        core.player.duck(false);
                        preview.reset();
                        reset_vad.store(true, Ordering::Relaxed);
                        if ptt.take().is_some() {
                            core.events.emit(0, "ptt", json!({"down": false, "by": "audio_gap"}));
                        }
                        ear = hands_free.then(|| fresh(EndpointCfg::LISTEN));
                        core.events.emit(0, "audio_gap", json!({"mid_utterance": mid}));
                        if mid {
                            core.events.say_on_screen("The microphone dropped out. Please say that again.");
                        }
                    }
                }
                if let Some(l) = ptt.as_mut() {
                    let heard_now = l.push(f);
                    if matches!(heard_now, Heard::Started) {
                        core.events.speech_started();
                    }
                    if l.nearly_full() {
                        let mut notice = core.events.notice.lock().unwrap();
                        if !notice.as_ref().is_some_and(|(at, n)| n == NEARLY_FULL && at.elapsed() < NOTICE_FOR) {
                            *notice = Some((Instant::now(), NEARLY_FULL.to_string()));
                        }
                    }
                    if partials && l.end.speaking {
                        // "What was the revenue in…" is not finished: wait longer before sending it.
                        if !ptt_held {
                            l.end.cfg.end_frames = ptt_end_frames(&preview.text());
                        }
                        preview.maybe(&core, l.snapshot(Preview::WINDOW));
                    }
                    // A pause after speech sends it; a request never begun is given up after a while.
                    let said = match heard_now {
                        Heard::Utterance(a, t) => Some((a, t)),
                        _ => None,
                    };
                    let given_up = said.is_none() && !l.end.speaking && ptt_since.elapsed() > PTT_GIVE_UP;
                    if said.is_some() || given_up {
                        let levels = l.levels;
                        // Sound the detector never counted as speech is still tried, and asked about before it is sent.
                        let quiet = (given_up && levels.loudest_dbfs > -48.0).then(|| l.take_anyway()).flatten();
                        core.doubtful.store(quiet.is_some(), Ordering::SeqCst);
                        let said = said.or(quiet);
                        sent_words = Some((preview.text(), heard_at(&core)));
                        ptt = None;
                        preview.reset();
                        core.events.emit(0, "ptt", json!({"down": false, "by": "pause"}));
                        match said {
                            Some((a, t)) => {
                                heard_count += 1;
                                heard(&core, &keep, heard_count, &a, &levels);
                                core.events.stamp_at(session::Stage::SpeechEnd, t);
                                core.events.stamp(session::Stage::EndpointDecided);
                                core.pressed.store(true, Ordering::SeqCst);
                                active = Some(start_turn(&core, Input::Audio(a, t)));
                            }
                            None => {
                                core.events.note_heard("no_speech", "");
                                core.events.emit(0, "no_speech", levels.json());
                                active = Some(start_turn(&core, Input::Phrase(nothing_heard(&levels))));
                            }
                        }
                        ear = hands_free.then(|| fresh(EndpointCfg::LISTEN));
                    }
                    continue;
                }
                // Push-to-talk, not held, nothing to stop and nothing asked: the audio goes nowhere.
                if mode == Mode::Ptt && active.is_none() && reply_until.is_none() && activated_until.is_none() && held.is_none()
                    && core.player.queued() == 0 {
                    ear = hands_free.then(|| fresh(EndpointCfg::LISTEN));
                    core.hearing.store(false, Ordering::SeqCst);
                    continue;
                }
                // Audio is actually coming out of the loudspeaker (not merely "a reply is running").
                let speaking = core.player.queued() > 0;
                if speaking && !core.chiming.load(Ordering::SeqCst) {
                    quiet_since = Instant::now();
                }
                // The spotter's window is kept filled all the time, so a word that began just before playback did is whole.
                if spotting && !speaking {
                    heard_over.extend((if f.spot.is_empty() { &f.pcm } else { &f.spot }).iter().copied());
                    while heard_over.len() > 16000 * 2 {
                        heard_over.pop_front();
                    }
                    heard_over2.extend(f.spot2.iter().copied());
                    while heard_over2.len() > 16000 * 2 {
                        heard_over2.pop_front();
                    }
                }
                if f.echo_ok != echo_was_ok {
                    echo_was_ok = f.echo_ok;
                    if !echo_was_ok {
                        let text = "Echo cancellation is failing, so talking over a reply is off until it recovers.";
                        eprintln!("{text}");
                        core.events.emit(0, "echo_cancel_failed", json!({}));
                        *core.events.notice.lock().unwrap() = Some((Instant::now(), text.into()));
                    }
                }
                if hands_free {
                    // Without barge-in the microphone is deaf only while we are audible and for 300 ms after.
                    // While the assistant is only thinking (retrieving, computing) nothing is playing, so the user can
                    // still interrupt or correct the request: speech then cancels it (a firm 256 ms onset, not a cough).
                    // A failing echo canceller counts as none: our own voice must not be taken for the user's (V25).
                    if (!barge || !f.echo_ok) && (speaking || quiet_since.elapsed() < Duration::from_millis(300)) {
                        if spotting && f.echo_ok {
                            let audio = if f.spot.is_empty() { &f.pcm } else { &f.spot };
                            heard_over2.extend(f.spot2.iter().copied());
                            while heard_over2.len() > 16000 * 2 {
                                heard_over2.pop_front();
                            }
                            heard_over.extend(audio.iter().copied());
                            heard_new += audio.len();
                            while heard_over.len() > 16000 * 2 {
                                heard_over.pop_front();
                            }
                            if dsp::dbfs(audio) > -45.0 {
                                (spot_voiced, spot_quiet) = (spot_voiced + 1, 0);
                            } else {
                                spot_quiet += 1;
                            }
                            let ended = spot_quiet == 3 && spot_voiced >= 3;
                            if spot_quiet >= 3 {
                                spot_voiced = 0;
                            }
                            // Every 0.25 s, and as soon as a sound ends; only when something is loud enough to be a voice.
                            spot_due |= ended || heard_new >= 16000 / 4;
                            if spot_due && jobs.spot.is_none() {
                                (heard_new, spot_due) = (0, false);
                                let window: Vec<f32> = heard_over.iter().copied().collect();
                                // The linear residual first; the second canceller's reading only when that one said nothing of use.
                                let second: Vec<f32> = heard_over2.iter().copied().collect();
                                let turn = active.as_ref().map(|a| a.turn.id);
                                jobs.spot(&core, &spot_names, [window, second], turn, f.captured, ended);
                            }
                        }
                        ear = Some(fresh(EndpointCfg::LISTEN));
                        core.hearing.store(false, Ordering::SeqCst);
                        overlap = None;
                        core.player.duck(false);
                        continue;
                    }
                    if let Some(l) = ear.as_mut() {
                        if !l.end.speaking {
                            l.end.cfg = listen(active.is_some());
                        }
                    }
                }
                let Some(l) = ear.as_mut() else {
                    status = "";
                    continue;
                };
                win_db = win_db.max(dsp::dbfs(&f.pcm));
                win_p = win_p.max(f.prob);
                let label = match (open || taken, l.end.speaking) {
                    (false, _) => "STANDBY",
                    (true, true) => "HEARING YOU",
                    _ => "LISTENING",
                };
                if (label != status || shown.elapsed() > Duration::from_millis(150)) && active.is_none() {
                    print!("{}", mic::meter(win_db, win_p, label));
                    let _ = std::io::stdout().flush();
                    (status, shown, win_db, win_p) = (label, Instant::now(), -90.0, 0.0);
                }
                // Held long enough and nothing more was said: commit it as it is.
                if held.as_ref().is_some_and(|(_, at)| at.elapsed() > held_wait) && !l.end.speaking {
                    let (a, t) = held.take().unwrap();
                    println!();
                    interrupt(&core, &mut active);
                    if std::mem::take(&mut held_bare) {
                        activated_until = Some(Instant::now() + activation + Duration::from_secs(1));
                        active = Some(start_turn(&core, Input::Chime));
                    } else {
                        core.events.emit(0, "endpoint", json!({"reason": "waited", "wait_ms": held_wait.as_millis() as u64}));
                        core.unfinished.store(true, Ordering::SeqCst);
                        active = Some(start_turn(&core, Input::Audio(a, t)));
                        (activated_until, reply_until) = (None, None);
                        if wake.is_some() && !continuous {
                            core.events.emit(0, "standby", json!({"asked": false}));
                        }
                    }
                }
                if partials && (open || taken) && l.end.speaking {
                    // A trailing "and" or "um" in the provisional text waits longer before even proposing an end.
                    l.end.cfg.end_frames = turn_policy::adaptive_end_frames(propose, &preview.text()).max(propose);
                    preview.maybe(&core, l.snapshot(Preview::WINDOW));
                }
                if let Some(voiced) = overlap.as_mut() {
                    *voiced += (f.prob > 0.5) as u32;
                    if *voiced >= OVERLAP_VOICED_FRAMES {
                        if jobs.overlap.is_none() {
                            let turn = active.as_ref().map(|a| a.turn.id);
                            jobs.overlap(&core, l.snapshot(Preview::WINDOW).0, turn);
                        }
                    } else if !l.end.speaking {
                        overlap = None; // too short to be an utterance at all
                        core.player.duck(false);
                    }
                }
                let quiet_frames = l.end.cfg.end_frames;
                let outcome = l.push(f);
                core.hearing.store(l.end.speaking, Ordering::SeqCst);
                // Words already taken as a request must not be spotted again as an interruption of its own reply.
                if matches!(outcome, Heard::Utterance(..)) {
                    jobs.spot = None;
                    spot_due = false;
                    (heard_new, _) = (0, heard_over.clear());
                }
                match outcome {
                    Heard::Started => {
                        core.events.speech_started();
                        preview.reset();
                        taken = open;
                        after_reply = hands_free && quiet_since.elapsed() < Duration::from_millis(1000);
                        answering = reply_until.is_some_and(|t| Instant::now() < t);
                        if taken {
                            core.events.emit(0, "speech_started", json!({}));
                        }
                        // The tail of the echo arrives a little after playback has drained.
                        let busy = active.as_ref().is_some_and(|a| !a.handle.is_finished()) || core.player.queued() > 0
                            || (barge && quiet_since.elapsed() < Duration::from_millis(500));
                        over_reply = hands_free && busy;
                        // In standby, talk over a reply or a running request cancels nothing by being sustained.
                        if over_reply && taken {
                            overlap = Some(0);
                            core.player.duck(true);
                        }
                    }
                    Heard::Utterance(a, t) => {
                        core.events.stamp_at(session::Stage::SpeechEnd, t);
                        core.events.stamp(session::Stage::EndpointDecided);
                        let mut shown_open = preview.ends_open();
                        sent_words = Some((preview.text(), heard_at(&core)));
                        preview.reset();
                        let levels = l.levels;
                        let mut awake = std::mem::take(&mut taken) || continuous || activated_until.is_some() || held.is_some();
                        let mut over = std::mem::take(&mut over_reply);
                        let mut overlapped = overlap.take().is_some();
                        let mut answered = std::mem::take(&mut answering);
                        jobs.overlap = None;
                        let mut a = a;
                        let mut before = vec![];
                        // Speech went on before the last piece was decided: it is one utterance, decided again as a whole.
                        // Unchecked speech from standby is not joined to what follows: it is discarded, never sent.
                        if let Some(last) = jobs.take_utterance().filter(|last| last.awake) {
                            awake = true;
                            over |= last.over_reply;
                            overlapped |= last.overlapped;
                            answered |= last.answering;
                            shown_open |= last.shown_open;
                            before = last.before;
                            let mut joined = last.piece;
                            joined.extend(a);
                            a = joined;
                        } else if let Some((audio, _)) = held.take() {
                            before = audio;
                        }
                        ear = hands_free.then(|| fresh(EndpointCfg::LISTEN));
                        // A short answer to "first or second?" is not a sentence to wait for; a long one is a new request.
                        let waiting_reply = core.awaiting.lock().unwrap().is_some() && a.len() < 16000 * 3;
                        jobs.decide(&core, turns.clone(), decide::Utterance {
                            before, piece: a, t, levels, awake, over_reply: over, overlapped, answering: answered, shown_open,
                            waiting_reply, after_reply, quiet_frames, names: wake.clone().unwrap_or_default(), wake_mode: mode == Mode::Wake,
                        });
                    }
                    Heard::Nothing => {
                        if !l.end.speaking {
                            core.events.speech_dropped();
                        }
                        // A bare "stop" while the reply is still being worked out is acted on without waiting out the
                        // ~700 ms that ends an ordinary utterance. Anything longer takes the usual route.
                        let thinking = over_reply && core.player.queued() == 0 && active.as_ref().is_some_and(|a| !a.handle.is_finished());
                        if !thinking || l.end.quiet_frames() != EARLY_STOP_QUIET_FRAMES {
                            continue;
                        }
                        let (so_far, samples) = l.snapshot(Preview::WINDOW);
                        if core.checker.is_none() || samples > EARLY_STOP_MAX_SAMPLES || jobs.early.is_some() {
                            continue;
                        }
                        let turn = active.as_ref().map(|a| a.turn.id);
                        jobs.early(&core, so_far, turn);
                    }
                }
            }
        }
    }
    interrupt(&core, &mut active);
    Ok(())
}

/// Provisional transcription while someone speaks, never submitted and never acted on. With the streaming recogniser only the
/// newly captured audio is sent, every ~0.3 s. Without it, the last 20 s are decoded again by the CPU recogniser every ~0.8 s.
/// Either way one request at a time, so nothing queues up, and a preview that arrives after its utterance ended is dropped.
#[derive(Default)]
struct Preview {
    stream: Option<Arc<engines::StreamServer>>,
    /// The latest provisional text of the current utterance.
    last: Arc<Mutex<String>>,
    /// Samples of the current utterance already given to the streaming recogniser.
    fed: std::cell::Cell<usize>,
    busy: Arc<AtomicBool>,
    epoch: Arc<std::sync::atomic::AtomicU64>,
    seen: std::cell::Cell<usize>,
}

impl Preview {
    /// 20 s of 16 kHz audio at most. Replayed on recordings (tools/partial_replay.py), an 8 s window lost the start of a 15 s
    /// utterance (19 of 47 words) and re-worded the shown text on 7 of 17 updates; 16 s kept every word and was stable on all
    /// updates, at about 130 ms per decode (median) on the CPU.
    const WINDOW: usize = 16000 * 20;
    const STEP: usize = 16000 * 4 / 5;
    const STREAM_STEP: usize = 16000 * 3 / 10;

    fn reset(&self) {
        self.epoch.fetch_add(1, Ordering::SeqCst);
        self.seen.set(0);
        self.fed.set(0);
        self.last.lock().unwrap().clear();
    }

    fn text(&self) -> String {
        self.last.lock().unwrap().clone()
    }

    fn ends_open(&self) -> bool {
        ends_open(&self.last.lock().unwrap())
    }

    /// The part of `window` (the end of an utterance `total` samples long) that has not been fed yet. Audio older than the
    /// window cannot be recovered, so a stall longer than 20 s loses words from the preview only.
    fn unfed(window: &[f32], total: usize, fed: usize) -> &[f32] {
        &window[window.len() - total.saturating_sub(fed).min(window.len())..]
    }

    fn maybe(&self, core: &Arc<Core>, (pcm, total): (Vec<f32>, usize)) {
        let step = if self.stream.is_some() { Self::STREAM_STEP } else { Self::STEP };
        if total < self.seen.get() + step || self.busy.load(Ordering::SeqCst) {
            return;
        }
        let pcm = match &self.stream {
            Some(_) => Self::unfed(&pcm, total, self.fed.get()).to_vec(),
            None => pcm,
        };
        self.fed.set(total);
        self.seen.set(total);
        self.busy.store(true, Ordering::SeqCst);
        let (core, busy, epoch) = (core.clone(), self.busy.clone(), self.epoch.clone());
        let mine = epoch.load(Ordering::SeqCst);
        let stream = self.stream.clone();
        let last = self.last.clone();
        std::thread::spawn(move || {
            let started = Instant::now();
            let text = match &stream {
                Some(s) => s.feed(mine, &pcm).ok(),
                None => core.checker.as_ref().and_then(|c| c.transcribe(&pcm, &Default::default()).ok()).map(|t| t.text),
            };
            busy.store(false, Ordering::SeqCst);
            if let Some(text) = text.filter(|t| !t.trim().is_empty() && epoch.load(Ordering::SeqCst) == mine && !pipeline::is_known_hallucination(t)) {
                if core.player.queued() > 0 && own_voice(&core, &text) {
                    return; // what we are saying must not be shown as what the person is saying
                }
                *last.lock().unwrap() = text.trim().to_string();
                core.events.emit(0, "partial", json!({"text": text.trim(), "audio_s": total as f64 / 16000.0, "decode_ms": started.elapsed().as_millis() as u64,
                                                      "provisional": true}));
            }
        });
    }
}

/// What another program may say through the control file. "1" and "2" answer the question on screen about which reading
/// was meant; nothing here approves an action.
fn is_control_line(line: &str) -> bool {
    matches!(line, "m" | "x" | "1" | "2" | "ptt start" | "ptt hold" | "ptt end" | "speak on" | "speak off") || line.starts_with("mode ")
}

/// Commands written to a file by another program (the desktop app: "m" mute, "x" stop speaking), one per line, read as they arrive.
/// Only lines appended after start-up are used. The file holds no audio and no text of anyone's questions.
fn watch_control_file(path: String, tx: Sender<String>) {
    std::thread::spawn(move || {
        let mut at = std::fs::metadata(&path).map(|m| m.len()).unwrap_or(0);
        loop {
            std::thread::sleep(Duration::from_millis(120));
            for line in appended_lines(std::path::Path::new(&path), &mut at) {
                if tx.send(line).is_err() {
                    return;
                }
            }
        }
    });
}

/// The whole command lines appended since `at`, reading only what is new. A file that shrank was started again.
fn appended_lines(path: &std::path::Path, at: &mut u64) -> Vec<String> {
    use std::io::{Read, Seek, SeekFrom};
    let Ok(len) = std::fs::metadata(path).map(|m| m.len()) else { return vec![] };
    if len < *at {
        *at = 0;
    }
    if len == *at {
        return vec![];
    }
    let mut fresh = Vec::new();
    let read = std::fs::File::open(path).and_then(|mut f| {
        f.seek(SeekFrom::Start(*at))?;
        f.take(64 * 1024).read_to_end(&mut fresh)
    });
    if read.is_err() {
        return vec![];
    }
    let end = match fresh.iter().rposition(|b| *b == b'\n') {
        Some(end) => end + 1,
        // Far longer than any command: passed over.
        None if fresh.len() == 64 * 1024 => fresh.len(),
        None => return vec![],
    };
    *at += end as u64;
    String::from_utf8_lossy(&fresh[..end]).lines().map(str::trim).filter(|l| is_control_line(l)).map(String::from).collect()
}

fn stdin_and_signals(control: Option<String>) -> anyhow::Result<Receiver<String>> {
    let (tx, rx): (Sender<String>, Receiver<String>) = unbounded();
    if let Some(path) = control {
        watch_control_file(path, tx.clone());
    }
    let t2 = tx.clone();
    ctrlc::set_handler(move || {
        let _ = t2.send("q".into());
    })?;
    std::thread::spawn(move || {
        for line in std::io::stdin().lock().lines().map_while(Result::ok) {
            if tx.send(line).is_err() {
                return;
            }
        }
        let _ = tx.send("q".into());
    });
    Ok(rx)
}

fn main() {
    if let Err(e) = run() {
        eprintln!("detail: {e:?}");
        eprintln!("Error: {}", startup_problem(&e.to_string()));
        std::process::exit(1);
    }
}

fn run() -> anyhow::Result<()> {
    let mut args = parse();
    // Driven by another program and not told where to publish: publish where the window looks, so that a session started
    // from the terminal is visible too.
    if args.cmd == "talk" && args.opts.contains_key("control") && !args.opts.contains_key("state-file") && !args.opts.contains_key("input-wav") {
        if let Some(p) = env_path("DOCKET_VOICE_STATE").or_else(|| run_file("voice-state.json")) {
            args.opts.insert("state-file".into(), p.display().to_string());
        }
    }
    let root = root().canonicalize()?;
    let gain = args.num("gain", 0.8)?.clamp(0.0, 1.0) as f32;
    // The echo canceller is selected through PULSE_SOURCE/PULSE_SINK, which only the "pulse" devices honour.
    let chosen_pulse = args.has("os-echo-cancel") || args.opts.contains_key("mic") || args.opts.contains_key("speaker");
    let via = |key: &str| args.opts.get(key).map(String::as_str).or_else(|| chosen_pulse.then_some("pulse"));
    let (input, output) = (via("input"), via("output"));
    match args.cmd.as_str() {
        "wake-match" => {
            let names = wake_names(&args);
            for line in std::io::stdin().lock().lines() {
                println!("{}", wake::wake(&line?, &names).is_some() as u8);
            }
            return Ok(());
        }
        "devices" => {
            for (title, kind) in [("Microphones (--mic)", "sources"), ("Loudspeakers (--speaker)", "sinks")] {
                println!("{title}:");
                for (_, desc) in mic::pulse_devices(kind)? {
                    println!("  {desc}");
                }
            }
            if args.has("verbose") {
                audio::list_devices()?;
            }
            return Ok(());
        }
        "mic" => {
            let _os_aec = args.has("os-echo-cancel").then(os_aec::OsEchoCancel::load).transpose()?;
            if let Some(m) = args.opts.get("mic") {
                println!("Microphone: {}", mic::select("sources", "PULSE_SOURCE", m)?.ok_or_else(|| {
                    let there: Vec<String> = mic::pulse_devices("sources").unwrap_or_default().into_iter().map(|d| d.1).collect();
                    anyhow::anyhow!("{m:?} is not connected. Plug it in or name one of these with --mic: {}", there.join(" | "))
                })?);
            }
            let aec = args.get("aec", "none").to_string();
            let mut vad = Some(load_vad(&root)?);
            let r = mic::diagnose(|rate| FrontEnd::new(rate, rate, aec::Aec::new(&aec).expect("echo canceller"), 60, vad.take().expect("once")),
                                  input, args.num("seconds", 10.0)?, args.opts.get("keep").map(String::as_str))?;
            println!("{}", serde_json::to_string_pretty(&r)?);
            return Ok(());
        }
        "aec-sim" => {
            // Simulated echo test over files only; no audio device is opened.
            let far = args.opts.get("far").ok_or_else(|| anyhow::anyhow!("--far WAV (the assistant's speech) is required"))?;
            let near = args.opts.get("near").ok_or_else(|| anyhow::anyhow!("--near WAV (the simulated user) is required"))?;
            let mut all = Vec::new();
            for kind in args.get("aec", "speex,webrtc").split(',') {
                all.push(aecsim::run(far, near, kind, args.num("delay-ms", 40.0)? as usize, args.num("echo-gain", 0.4)? as f32,
                                     args.num("near-start", 3.0)? as f32, args.opts.get("out").map(String::as_str))?);
            }
            println!("{}", serde_json::to_string_pretty(&all)?);
            return Ok(());
        }
        "echo" => {
            let wav = args.opts.get("wav").ok_or_else(|| anyhow::anyhow!("--wav is required"))?;
            let r = measure::echo(load_vad(&root)?, wav, gain, input, output, args.opts.get("keep").map(String::as_str))?;
            println!("{}", serde_json::to_string_pretty(&r)?);
            return Ok(());
        }
        "probe" => return probe::run(&root, args.rest.first().map(String::as_str).unwrap_or(""), &args.opts, gain),
        "talk" | "bench" | "batch" | "cancel-test" | "say" => {}
        _ => {
            println!("{HELP}");
            return Ok(());
        }
    }

    let _lock = (args.cmd == "talk" && !args.has("input-wav"))
        .then(|| only_instance(&env_path("DOCKET_VOICE_LOCK").or_else(|| run_file("voice.lock")).unwrap_or_else(|| std::env::temp_dir().join("docket-voice.lock"))))
        .transpose()?;
    // A saved device that is not plugged in does not stop voice: the default is used, and said.
    let route = |option: &str, kind: &str, var: &str, title: &str| -> anyhow::Result<bool> {
        let Some(wanted) = args.opts.get(option) else { return Ok(false) };
        Ok(match mic::select(kind, var, wanted) {
            Ok(Some(found)) => {
                eprintln!("{title}: {found}");
                false
            }
            Ok(None) => {
                eprintln!("{title} {wanted:?} is not connected; using the system default");
                true
            }
            Err(e) => return Err(e),
        })
    };
    let mic_missing = route("mic", "sources", "PULSE_SOURCE", "Microphone")?;
    let speaker_missing = route("speaker", "sinks", "PULSE_SINK", "Loudspeaker")?;
    // After the devices are chosen, so that cancellation is built on them; before any device is opened.
    let _os_aec = args.has("os-echo-cancel").then(os_aec::OsEchoCancel::load).transpose()?;
    let socket = args.opts.get("socket").cloned().or_else(|| std::env::var("DOCKET_SOCKET").ok()).map(PathBuf::from);
    let brain: Box<dyn engines::Answerer> = match args.get("answerer", "kernel") {
        "docket" => {
            let socket = socket.clone().ok_or_else(|| anyhow::anyhow!("pass --socket or set DOCKET_SOCKET (the real daemon is never assumed)"))?;
            let choice = docket::ScopeChoice { source: args.opts.get("source").map(String::as_str),
                folder: args.opts.get("folder").map(String::as_str), documents: args.opts.get("documents").map(String::as_str) };
            docket::set_record_socket(&socket);
            let d = docket::DocketAnswerer::connect(&socket, choice)?;
            eprintln!("Answering through docketd; scope: {}", d.describe_scope());
            Box::new(d)
        }
        "kernel" => {
            let socket = socket.clone().ok_or_else(|| anyhow::anyhow!("pass --socket or set DOCKET_SOCKET (the real daemon is never assumed)"))?;
            // The kernel has no folder scope. Refused rather than ignored: the person would believe it applied.
            anyhow::ensure!(!args.has("folder"), "--folder is not supported by the agent kernel; use --source or --documents");
            let k = kernel::KernelAnswerer::connect(&socket, args.opts.get("source").map(String::as_str), args.opts.get("documents").map(String::as_str),
                                                    args.opts.get("conversation").map(String::as_str))?;
            eprintln!("Answering through the docketd agent kernel (the one conversation store shared with the desktop).");
            Box::new(k)
        }
        "ollama" => Box::new(engines::Ollama::new(settings::model(args.opts.get("llm").map(String::as_str)), settings::reasoning())),
        other => anyhow::bail!("unknown answerer {other}"),
    };
    let confirm = match args.get("confirm", "risky") {
        _ if args.cmd != "talk" => Confirm::Never,
        "risky" => Confirm::Risky,
        "always" => Confirm::Always,
        other => anyhow::bail!("--confirm is risky or always, not {other}"),
    };
    let vad = load_vad(&root)?;
    let events = Events::new(args.opts.get("log").map(String::as_str), args.has("verbose"))?;
    let stats = Arc::new(audio::DeviceStats::default());
    // `--input-wav` replaces the microphone and loudspeaker with a simulated room (audio::virtual_room): no device is opened.
    let sim = args.opts.get("input-wav").cloned();
    anyhow::ensure!(sim.is_none() || args.cmd == "talk", "--input-wav is for talk");
    let (_out, player, far_rx, far_tx) = match sim {
        Some(_) => {
            let (tx, rx) = crossbeam_channel::bounded(256);
            (None, Arc::new(audio::Player::new(48000)), rx, Some(tx))
        }
        None => {
            let (out, player, rx) = audio::playback(output, gain, stats.clone())?;
            (Some(out), player, rx, None)
        }
    };
    eprintln!("Starting speech engines...");
    // The speech engines load side by side: one after another, the first press waited for the sum of them.
    let loading = Instant::now();
    let prompt = (args.get("wake", "off") == "on" && args.get("stt-prompt", "off") == "on").then(|| format!("Hey {}.", args.get("assistant", "Docket")));
    // One Parakeet serves both roles when it is what the recogniser resolves to (V39).
    let check_with = args.get("stt-check", "parakeet");
    let share = check_with == "parakeet" && engines::WhisperServer::expects_parakeet(&root, args.get("stt", "auto"));
    let speaking = args.get("speak", "on") != "off";
    let (stt, checker, tts) = std::thread::scope(|scope| {
        let stt = scope.spawn(|| engines::WhisperServer::named(&root, args.get("stt", "auto")));
        let checker = scope.spawn(|| match check_with {
            "off" => Ok(None),
            _ if share => Ok(None),
            name => engines::WhisperServer::named(&root, name).map(Some),
        });
        let tts = if speaking {
            start_tts(&root, &args).map(|t| Box::new(t) as Box<dyn engines::TtsEngine>)
        } else {
            let (root, later) = (root.clone(), Args { cmd: args.cmd.clone(), opts: args.opts.clone(), rest: Vec::new() });
            Ok(Box::new(engines::LazyTts::new(Box::new(move || Ok(Box::new(start_tts(&root, &later)?) as Box<dyn engines::TtsEngine>)))) as _)
        };
        (stt.join().expect("recogniser loader"), checker.join().expect("checker loader"), tts)
    });
    let stt = stt?.with_prompt(prompt);
    let (stt_is_parakeet, tts) = (stt.is_parakeet(), tts?);
    let kept = |e: engines::WhisperServer| Arc::new(engines::Remembering::new(e)) as Arc<dyn engines::SttEngine>;
    let stt = kept(stt);
    let mut checker = checker?.map(kept);
    if share {
        // The recogniser fell back to something else: the checker is loaded after all.
        checker = Some(if stt_is_parakeet { stt.clone() } else { kept(engines::WhisperServer::named(&root, "parakeet")?) });
    }
    eprintln!("Speech engines ready in {:.1} s", loading.elapsed().as_secs_f64());
    let core = Arc::new(Core {
        root: root.clone(),
        events: events.clone(),
        player: player.clone(),
        stats: stats.clone(),
        // The assistant's name is given to whisper as its initial prompt so that it is spelled the same way each time.
        stt: Box::new(stt),
        checker: checker.map(|c| Box::new(c) as Box<dyn engines::SttEngine>),
        tts,
        brain,
        confirm,
        awaiting: Mutex::new(None),
        unfinished: AtomicBool::new(false),
        confirm_rounds: std::sync::atomic::AtomicU32::new(0),
        sleep: AtomicBool::new(false),
        last_sources: Mutex::new(Vec::new()),
        proactivity: match args.get("proactivity", "low") { p @ ("off" | "low" | "balanced" | "high") => p.to_string(), other => anyhow::bail!("--proactivity is off, low, balanced or high, not {other}") },
        offer: Mutex::new(None),
        offered: Mutex::new(Vec::new()),
        last_result: Mutex::new(None),
        voiced: Default::default(),
        assistant: args.get("assistant", "Docket").to_string(),
        wake_names: if args.get("wake", "off") == "on" { wake_names(&args) } else { vec![] },
        spot_names: wake_names(&args),
        hearing: AtomicBool::new(false),
        named_interrupt: Default::default(),
        pressed: Default::default(),
        doubtful: Default::default(),
        deafen: Default::default(),
        cut_off: Default::default(),
        push_to_talk: Default::default(),
        clarifying: Default::default(),
        chiming: Default::default(),
        speak_replies: AtomicBool::new(args.get("speak", "on") != "off"),
        wait_playback: args.cmd != "batch",
        capture: (args.cmd == "batch").then(|| Mutex::new(Vec::new())),
        history: Mutex::new(Vec::new()),
    });
    events.emit(0, "session_start", json!({"stt": core.stt.name(), "tts": core.tts.name(), "output_rate": player.rate,
                                           "root": core.root.display().to_string()}));

    if args.cmd == "say" {
        // Exactly the path a reply takes (synthesis, resampling, playback queue), for comparing with the engine's own WAV.
        pipeline::say_now(&core, &core.events.new_turn(), &args.rest.join(" "))?;
        std::thread::sleep(Duration::from_millis(300));
        return Ok(());
    }
    if args.cmd == "batch" {
        return harness::batch(&core, args.opts.get("audio-out").map(String::as_str));
    }
    if args.cmd == "cancel-test" {
        let need = |k: &str| args.opts.get(k).map(String::as_str).ok_or_else(|| anyhow::anyhow!("--{k} is required"));
        let report = harness::cancel_test(&core, harness::CancelCfg {
            socket: socket.as_deref().ok_or_else(|| anyhow::anyhow!("--socket is required"))?,
            daemon_pid: need("daemon-pid")?.parse()?,
            wav: need("wav")?,
            question: need("question")?,
            compute_question: need("compute-question")?,
            follow_up: need("follow-up")?,
            repeats: args.num("repeats", 1.0)? as usize,
        })?;
        std::fs::write(need("report")?, serde_json::to_string_pretty(&report)?)?;
        return Ok(());
    }
    if args.cmd == "bench" {
        let cfg = measure::BenchCfg {
            wavs: args.rest.clone(),
            turns: args.num("turns", 10.0)? as usize,
            minutes: args.num("minutes", 0.0)?,
            interrupt_every: args.num("interrupt-every", 0.0)? as usize,
        };
        let report = measure::bench(&core, vad, cfg)?;
        let text = serde_json::to_string_pretty(&report)?;
        if let Some(p) = args.opts.get("report") {
            std::fs::write(p, &text)?;
        }
        let mut head = report.clone();
        head.as_object_mut().unwrap().remove("turn_rows");
        println!("{}", serde_json::to_string_pretty(&head)?);
        return Ok(());
    }

    // Before the microphone is opened, so that it cannot hear this.
    if let Some(notice) = fallback_notice(mic_missing, speaker_missing) {
        core.events.say_on_screen(&notice);
        if sim.is_none() {
            if let Err(e) = pipeline::say_now(&core, &core.events.new_turn(), &notice) {
                eprintln!("cannot say the device notice: {e}");
            }
        }
    }
    let aec = aec::Aec::new(args.get("aec", "none"))?;
    // The cancellers for hearing "stop" over a reply cost CPU the whole time: only when that is on.
    let spot_aec = (args.get("aec", "none") == "none" && !args.has("barge-in") && args.get("voice-stop", "off") == "on")
        .then(|| anyhow::Ok((aec::Aec::new(args.get("spot-aec", "speex-linear"))?, aec::Aec::new(args.get("spot-aec2", "webrtc-low"))?))).transpose()?;
    let (_in, mic_rx, mic_rate, script_end) = match &sim {
        Some(path) => {
            let speech = dsp::read_wav(path, 16000)?;
            let (mtx, mrx) = crossbeam_channel::bounded(256);
            let (qtx, qrx) = unbounded::<String>();
            let (echo, delay, tail) = (args.num("echo-gain", 0.0)? as f32, args.num("echo-delay-ms", 80.0)? as u32, args.num("tail", 20.0)?);
            let (p, st, far) = (player.clone(), stats.clone(), far_tx.expect("made with the simulated room"));
            let marks = events.clone();
            std::thread::spawn(move || {
                // The recording's own timeline starts here; measurements are taken against this line.
                marks.emit(0, "room_start", json!({}));
                audio::virtual_room(speech, p, far, mtx, st, echo, delay, Duration::from_secs_f64(tail));
                let _ = qtx.send("q".into());
            });
            (None, mrx, 16000, Some(qrx))
        }
        None => {
            let (stream, rx, rate) = audio::capture(input, stats.clone())?;
            (Some(stream), rx, rate, None)
        }
    };
    let (ftx, frames) = unbounded::<Frame>();
    let (rate, st) = (player.rate, stats.clone());
    let reset_vad = Arc::new(AtomicBool::new(false));
    let reset_in = reset_vad.clone();
    let ev_lost = events.clone();
    // A microphone chosen with --mic that is unplugged does not go quiet: the sound server moves the stream to another
    // source (another microphone, or even a loudspeaker's monitor). Watch for the chosen one and stop listening without it.
    let mic_gone = Arc::new(AtomicBool::new(false));
    if let (true, None, Ok(name)) = (args.opts.contains_key("mic") && !mic_missing, &sim, std::env::var("PULSE_SOURCE")) {
        let (gone, ev) = (mic_gone.clone(), events.clone());
        std::thread::spawn(move || loop {
            std::thread::sleep(Duration::from_secs(1));
            let Ok(sources) = mic::pulse_devices("sources") else { continue };
            let mut missing = !sources.iter().any(|(n, _)| *n == name);
            // The sound server moved our stream to another microphone when this one left; it is brought back before anything
            // is listened to again.
            if !missing && gone.load(Ordering::Relaxed) {
                missing = !mic::reclaim(&name);
            }
            if gone.swap(missing, Ordering::Relaxed) != missing {
                let (event, message) = if missing {
                    ("audio_lost", "The chosen microphone was removed. KIVON is not listening until it is back.")
                } else {
                    ("audio_restored", "The chosen microphone is back.")
                };
                *ev.fault.lock().unwrap() = missing.then(|| ("device_lost", message.to_string()));
                ev.emit(0, event, json!({"device": "microphone", "message": message}));
                eprintln!("\n{message}");
            }
        });
    }
    std::thread::spawn(move || {
        // 40 ms: where echo_ref places the reference relative to its echo.
        let mut fe = FrontEnd::new(mic_rate, rate, aec, 40, vad);
        if let Some((s, second)) = spot_aec {
            fe.spot_with(s, second);
        }
        // A microphone that vanishes (unplugged, suspended by the sound server) stops delivering audio without closing the channel.
        // After 2 s of nothing the state is reported as lost instead of staying "listening"; delivery resuming reports it restored.
        let mut lost_since: Option<Instant> = None;
        loop {
            // The sound server was restarted or the device's stream broke: these streams never recover, and left alone the
            // program stays up, deaf, with a callback spinning. Say so and stop; starting it again reconnects.
            if st.stream_errors.load(Ordering::Relaxed) >= audio::FAILED_STREAM {
                let message = "The audio system stopped or was restarted. Restart the voice companion.";
                ev_lost.emit(0, "audio_lost", json!({"device": "sound system", "message": message}));
                eprintln!("\n{message}");
                std::process::exit(3);
            }
            let c = match mic_rx.recv_timeout(Duration::from_secs(2)) {
                Ok(c) => c,
                Err(crossbeam_channel::RecvTimeoutError::Timeout) => {
                    if lost_since.is_none() {
                        lost_since = Some(Instant::now());
                        *ev_lost.fault.lock().unwrap() = Some(("no_audio", "No audio is arriving from the microphone. It may have been unplugged or taken by another program.".to_string()));
                        ev_lost.emit(0, "audio_lost", json!({"device": "microphone", "message": "No audio from the microphone for 2 seconds. It may have been unplugged or taken by another program. KIVON is not listening."}));
                    }
                    continue;
                }
                Err(_) => {
                    ev_lost.emit(0, "audio_lost", json!({"device": "microphone", "message": "The microphone stream ended. Restart the voice companion."}));
                    return;
                }
            };
            if mic_gone.load(Ordering::Relaxed) {
                continue; // the chosen microphone is gone: whatever is being delivered instead was not chosen
            }
            if let Some(t) = lost_since.take() {
                ev_lost.fault.lock().unwrap().take_if(|f| f.0 == "no_audio");
                ev_lost.emit(0, "audio_restored", json!({"device": "microphone", "lost_s": t.elapsed().as_secs_f64().round()}));
            }
            if reset_in.swap(false, Ordering::Relaxed) {
                fe.reset_vad();
            }
            for r in far_rx.try_iter() {
                fe.reference(&r);
            }
            match fe.push(&c.samples, c.captured) {
                Ok(fs) => {
                    for f in fs {
                        if ftx.send(f).is_err() {
                            return;
                        }
                    }
                }
                Err(e) => {
                    eprintln!("audio front end stopped: {e}; dropped chunks: {}", st.capture_dropped.load(Ordering::Relaxed));
                    return;
                }
            }
        }
    });
    let cmds = match script_end {
        Some(end) => end, // the recording decides when the session is over
        None => stdin_and_signals(args.opts.get("control").cloned())?,
    };
    // Hands-free: the turn model can hold a sentence that sounds unfinished until the speaker goes on.
    let turns: Option<Arc<dyn decide::TurnEnd>> = (args.has("hands-free") && args.get("turn-model", "on") != "off")
        .then(|| engines::TurnModel::start(&core.root))
        .and_then(|m| m.map_err(|e| eprintln!("turn model unavailable ({e}); unfinished sentences are recognised from their words only")).ok())
        .map(|m| Arc::new(m) as Arc<dyn decide::TurnEnd>);
    talk(&args, core.clone(), frames, cmds, &reset_vad, turns)?;
    events.emit(0, "session_end", json!({
        "capture_dropped": stats.capture_dropped.load(Ordering::Relaxed),
        "capture_xruns": stats.capture_xruns.load(Ordering::Relaxed),
        "playback_xruns": stats.playback_xruns.load(Ordering::Relaxed),
        "starvations": stats.starvations.load(Ordering::Relaxed),
        "stale_events_rejected": events.stale_rejected.load(Ordering::SeqCst),
    }));
    Ok(())
}

#[cfg(test)]
mod preview_tests {
    use super::Preview;

    #[test]
    fn only_new_audio_is_fed_and_nothing_twice() {
        let utterance: Vec<f32> = (0..100).map(|i| i as f32).collect();
        assert_eq!(Preview::unfed(&utterance[..40], 40, 0), &utterance[..40]);      // opening words included
        assert_eq!(Preview::unfed(&utterance[..70], 70, 40), &utterance[40..70]);
        assert_eq!(Preview::unfed(&utterance[..70], 70, 70), &utterance[..0]);
        assert_eq!(Preview::unfed(&utterance[60..100], 100, 0), &utterance[60..]); // a window shorter than the backlog
    }
}

#[cfg(test)]
mod overlap_tests {
    use super::{ends_open, is_acknowledgment, is_dismissal, pipeline};

    #[test]
    fn stop_means_stop_and_a_request_is_not_a_dismissal() {
        let names = ["kivon".to_string()];
        for stop in ["Stop.", "Never mind.", "Stop, never mind.", "Hey Kivon, stop.", "Okay, that's enough"] {
            assert!(is_dismissal(stop, &names), "{stop}");
        }
        for request in ["Stop the March comparison and show April", "What did we cancel?", "Mm-hmm"] {
            assert!(!is_dismissal(request, &names), "{request}");
        }
    }

    #[test]
    fn our_own_voice_coming_back_is_not_a_request() {
        let said = ["You have four documents: the Harbor Menu Prices spreadsheet, the Harbor Sales spreadsheet.".to_string(), "The revenue made in March was ten thousand four hundred fifty dollars.".to_string(), "One moment.".to_string(), "You have four documents: the Staff Handbook and the Supplier Agreement.".to_string()];
        for echo in ["One moment.", "moment", "you have four documents, the staff", "Handbook and the supplier agreement", "The revenue made at large was $10.", "The harbor menu price is spread free."] {
            assert!(pipeline::is_own_voice(echo, &said), "{echo}");
        }
        for person in ["stop", "what is the notice period in the supplier agreement", "one moment, what about April", "what was the revenue in April", "how much was March"] {
            assert!(!pipeline::is_own_voice(person, &said), "{person}");
        }
    }

    #[test]
    fn the_pause_that_sends_follows_the_words() {
        assert!(super::ptt_end_frames("what was the revenue in March?") < super::ptt_end_frames("what was the revenue in March"));
        assert!(super::ptt_end_frames("what was the revenue in") > super::ptt_end_frames("what was the revenue in March"));
        assert_eq!(super::ptt_end_frames("who did we sign with?"), super::PTT_END_FRAMES);
        assert_eq!(super::ptt_end_frames(""), super::PTT_END_FRAMES);
    }

    #[test]
    fn ordinary_talk_is_not_reported_as_a_missed_request() {
        use crate::listening::Mode;
        let names = ["kivon".to_string()];
        assert!(super::near_miss(Mode::Wake, "Kivon, what was revenue?", &names));
        assert!(!super::near_miss(Mode::Wake, "we should have lunch", &names));
        assert!(!super::near_miss(Mode::Ptt, "Kivon, what was revenue?", &names));
    }

    #[test]
    fn a_press_with_nothing_heard_says_why() {
        let silent = crate::frontend::Levels { frames: 100, peak: 0.0, loudest_dbfs: -90.0, ..Default::default() };
        assert!(super::nothing_heard(&silent).contains("silence"));
        let loud = crate::frontend::Levels { frames: 100, peak: 0.3, loudest_dbfs: -12.0, ..Default::default() };
        assert_eq!(super::nothing_heard(&loud), super::pipeline::NOT_CAUGHT);
    }

    #[test]
    fn failures_name_a_cause_and_an_action() {
        assert!(super::friendly_error("Connection refused (os error 111)", "Kivon").contains("Restart Kivon"));
        assert!(super::friendly_error("the generation cap is reached", "Kivon").contains("limit"));
        assert!(super::friendly_error("the capital of France", "Kivon").starts_with("Something"));
        assert!(super::startup_problem("parakeet exited during startup: exit status: 1").contains("speech engine"));
        assert_eq!(super::startup_problem(super::ALREADY_RUNNING), super::ALREADY_RUNNING);
    }

    #[test]
    fn old_audio_and_audio_after_a_hole_are_recognised() {
        use super::{arrival, Arrival, Duration, Instant};
        let now = Instant::now();
        let ago = |ms: u64| now - Duration::from_millis(ms);
        assert_eq!(arrival(ago(100), Some(ago(132)), ago(5000), now), Arrival::Fine);
        assert_eq!(arrival(ago(900), None, ago(500), now), Arrival::Stale, "captured before the press");
        assert_eq!(arrival(ago(4000), None, ago(9000), now), Arrival::Stale, "queued too long");
        assert_eq!(arrival(ago(100), Some(ago(2500)), ago(9000), now), Arrival::AfterGap);
    }

    #[test]
    fn only_one_program_listens() {
        let path = std::env::temp_dir().join(format!("docket-voice-lock-{}", std::process::id()));
        let first = super::only_instance(&path).unwrap();
        assert!(super::only_instance(&path).is_err());
        drop(first);
        assert!(super::only_instance(&path).is_ok());
        let _ = std::fs::remove_file(path);
    }

    #[test]
    fn the_buttons_that_answer_which_did_you_mean_reach_the_runtime() {
        for line in ["1", "2", "x", "m", "speak off", "ptt start", "ptt end", "mode wake"] {
            assert!(super::is_control_line(line), "{line}");
        }
        for line in ["q", "t open the file", "w /tmp/a.wav", "e edited", "yes", "approve"] {
            assert!(!super::is_control_line(line), "{line}");
        }
    }

    #[test]
    fn a_sentence_ending_on_an_article_is_unfinished() {
        for open in ["what is the notice period in the", "compare March and", "Tell me about a"] {
            assert!(ends_open(open), "{open}");
        }
        for done in ["what documents do I have?", "who is this for", "what is it made of", "Stop."] {
            assert!(!ends_open(done), "{done}");
        }
    }

    #[test]
    fn listener_noises_do_not_cancel_but_requests_do() {
        for noise in ["Mm-hmm.", "MMHUM.", "Memh", "Memham.", "Okay.", "Yeah", "I see.", "", "Uh huh"] {
            assert!(is_acknowledgment(noise, false), "{noise}");
        }
        for request in ["Stop.", "Never mind", "No, April", "Wait", "What about costs?", "Thank you, that's enough"] {
            assert!(!is_acknowledgment(request, false), "{request}");
        }
        assert!(!is_acknowledgment("Yes.", true) && is_acknowledgment("Mm-hmm", true));
    }
}

#[cfg(test)]
mod control_file_tests {
    #[test]
    fn only_new_whole_command_lines_are_read() {
        let path = std::env::temp_dir().join(format!("voice-control-{}", std::process::id()));
        std::fs::write(&path, "m\nptt hold\nrm -rf\nx").unwrap();
        let mut at = 0;
        assert_eq!(super::appended_lines(&path, &mut at), ["m", "ptt hold"]);
        assert!(super::appended_lines(&path, &mut at).is_empty(), "the unfinished line waits");
        std::fs::OpenOptions::new().append(true).open(&path).and_then(|mut f| std::io::Write::write_all(&mut f, b"\nptt end\n")).unwrap();
        assert_eq!(super::appended_lines(&path, &mut at), ["x", "ptt end"]);
        std::fs::write(&path, "1\n").unwrap();
        assert_eq!(super::appended_lines(&path, &mut at), ["1"], "a file started again is read from its start");
        std::fs::remove_file(&path).unwrap();
    }
}
