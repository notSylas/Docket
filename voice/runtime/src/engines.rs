//! Interchangeable speech-to-text, text-to-speech and answering engines.
use std::io::{BufRead, BufReader, Read, Write};
use std::path::Path;
use std::process::Command;

use serde_json::{json, Value};

use docket_proto::api::{AskResult, Phase};

use crate::http;
use crate::proc::{free_port, Server};
use crate::session::Cancel;

pub trait SttEngine: Send + Sync {
    fn name(&self) -> String;
    /// `pcm` is 16 kHz mono.
    fn transcribe(&self, pcm: &[f32], cancel: &Cancel) -> anyhow::Result<Transcript>;
}

#[derive(Default, Clone)]
pub struct Transcript {
    pub text: String,
    /// (word, recognizer probability), where the engine reports it. Not a calibrated probability.
    pub words: Vec<(String, f64)>,
}

pub trait TtsEngine: Send + Sync {
    fn name(&self) -> String;
    fn rate(&self) -> u32;
    /// Streams mono audio into `sink`; stops early when `sink` returns false or the turn is cancelled.
    fn synthesize(&self, text: &str, cancel: &Cancel, sink: &mut dyn FnMut(&[f32]) -> bool) -> anyhow::Result<()>;
}

/// The seam where the authorized Docket pipeline must plug in, so that voice and typed questions share one path.
pub trait Answerer: Send + Sync {
    /// Names the user may say that the recognizers should be checked against (authorized documents).
    fn vocabulary(&self) -> Vec<String> {
        Vec::new()
    }
    fn answer(&self, history: &[(String, String)], question: &str, cancel: &Cancel, on: &mut dyn FnMut(Progress)) -> anyhow::Result<Outcome>;
    /// True when the answerer keeps the conversation itself: the runtime then makes no offers, replays nothing and
    /// keeps no history of its own.
    fn owns_conversation(&self) -> bool {
        false
    }
    /// What the recogniser delivered for the request about to be answered; None for typed text. Always said right before
    /// `answer`, so that nothing from an utterance that went no further is attached to a later request.
    fn heard(&self, _heard: Option<Value>) {}
    /// Identifies what a request sent now would be asked about (the documents selected). A question still waiting for
    /// "first or second" is dropped when this changes.
    fn context_stamp(&self) -> String {
        String::new()
    }
    /// The current state of the named documents, or None when any of them can no longer be used (or that cannot be checked).
    /// An answer is repeated only if this is unchanged since it was given.
    fn evidence_stamp(&self, _names: &[String]) -> Option<String> {
        Some(String::new())
    }
}

pub enum Progress<'a> {
    /// Text that may be spoken as it arrives. The Docket answerer never sends this: its partial text is unvalidated.
    Token(&'a str),
    Phase(Phase),
}

#[derive(Default)]
pub struct Outcome {
    pub meta: Value,
    /// A final, validated answer to be spoken as a whole. `None` for streamed chat answers.
    pub verified: Option<Box<AskResult>>,
    /// Short prompts that ask the person to approve something. Spoken after the answer and uninterruptible once
    /// begun: talking over one does not skip the question, an explicit "stop" does.
    pub approvals: Vec<String>,
    /// The reply is a question back ("which month?"): the answer may come without the wake phrase.
    pub asks: bool,
    /// What has already been said aloud while the reply was being written. The result's speech skips it.
    pub said: String,
}

pub struct WhisperServer {
    server: Server,
    model: String,
    /// Context given to whisper.cpp as its initial prompt: it biases spelling toward words that appear in it.
    prompt: Option<String>,
}

/// The accurate recogniser. Measured on Indian-English speech (tools/stt_eval.py): about 70 ms on the GPU and roughly half
/// the errors of small.en under background voices.
pub const GPU_STT: &str = "ggml-large-v3-turbo-q5_0.bin";
/// What runs when the GPU path is not available.
pub const CPU_STT: &str = "ggml-small.en.bin";
/// The GPU recogniser holds about 1.3 GB; leave room for it before choosing it.
const GPU_STT_NEEDS: u64 = 1_700_000_000;

/// Free memory on the discrete GPU (the largest card), if the kernel reports it.
fn free_vram() -> Option<u64> {
    let read = |p: std::path::PathBuf| std::fs::read_to_string(p).ok()?.trim().parse::<u64>().ok();
    (0..8).filter_map(|i| {
        let d = std::path::PathBuf::from(format!("/sys/class/drm/card{i}/device"));
        Some((read(d.join("mem_info_vram_total"))?, read(d.join("mem_info_vram_used"))?))
    }).max_by_key(|(total, _)| *total).map(|(total, used)| total.saturating_sub(used))
}

/// Why the GPU recogniser cannot be used, or None when it can.
fn gpu_stt_blocker(built: bool, model: bool, free: Option<u64>) -> Option<&'static str> {
    if !built { return Some("the GPU build of whisper.cpp is missing (voice-rd/setup-rc.sh)"); }
    if !model { return Some("the turbo model file is missing"); }
    match free {
        Some(f) if f >= GPU_STT_NEEDS => None,
        Some(_) => Some("too little free GPU memory"),
        None => Some("no GPU memory information"),
    }
}

/// CPU threads for whisper.cpp: what this process may use (cgroup and affinity limits included), leaving two for audio and the
/// window, at most 16. DOCKET_VOICE_THREADS overrides it.
fn stt_threads(cores: usize, chosen: Option<String>) -> usize {
    chosen.and_then(|c| c.parse().ok()).filter(|n| (1..=64).contains(n)).unwrap_or_else(|| cores.saturating_sub(2).clamp(1, 16))
}

impl WhisperServer {
    /// A whisper.cpp model file name. Turbo models run on the GPU build, everything else on the CPU build.
    pub fn start(root: &Path, model: &str) -> anyhow::Result<Self> {
        let gpu = model.contains("turbo");
        let port = free_port()?;
        let build = if gpu { "build/whisper.cpp/build-hip" } else { "build/whisper.cpp/build" };
        let mut cmd = Command::new(root.join(build).join("bin/whisper-server"));
        let cores = std::thread::available_parallelism().map_or(4, |n| n.get());
        let threads = stt_threads(cores, std::env::var("DOCKET_VOICE_THREADS").ok()).to_string();
        cmd.arg("-m").arg(root.join("models/whisper").join(model)).args(["-t", &threads, "--host", "127.0.0.1", "--port", &port.to_string()]);
        let name = format!("whisper.cpp {model} ({})", if gpu { "GPU" } else { "CPU" });
        Ok(WhisperServer { server: Server::start(cmd, port, "whisper-server")?, model: name, prompt: None })
    }

    /// The default: GPU turbo when it can run, otherwise Parakeet (or small.en) on the CPU, saying why.
    pub fn best(root: &Path) -> anyhow::Result<Self> {
        let hip = root.join("build/whisper.cpp/build-hip/bin/whisper-server");
        match gpu_stt_blocker(hip.is_file(), root.join("models/whisper").join(GPU_STT).is_file(), free_vram()) {
            None => match Self::start(root, GPU_STT) {
                Ok(s) => return Ok(s),
                Err(e) => eprintln!("speech recognition: GPU recogniser failed to start ({e}); using the CPU one"),
            },
            Some(why) => eprintln!("speech recognition: using a CPU recogniser because {why}"),
        }
        // Parakeet first: measured more accurate and faster on the CPU than small.en, which misheard "data import".
        if Self::has_parakeet(root) {
            match Self::parakeet(root) {
                Ok(s) => return Ok(s),
                Err(e) => eprintln!("speech recognition: Parakeet failed to start ({e}); using small.en"),
            }
        }
        Self::start(root, CPU_STT)
    }

    fn has_parakeet(root: &Path) -> bool {
        root.join("models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8/tokens.txt").is_file()
    }

    /// Whether starting `name` is expected to load Parakeet, so that the checker need not load a second copy of it.
    pub fn expects_parakeet(root: &Path, name: &str) -> bool {
        let hip = root.join("build/whisper.cpp/build-hip/bin/whisper-server");
        let gpu = gpu_stt_blocker(hip.is_file(), root.join("models/whisper").join(GPU_STT).is_file(), free_vram()).is_none();
        name == "parakeet" || (name == "auto" && !gpu && Self::has_parakeet(root))
    }

    pub fn is_parakeet(&self) -> bool {
        self.model.starts_with("parakeet")
    }

    /// Parakeet behind the same /inference protocol (tools/parakeet_server.py).
    pub fn parakeet(root: &Path) -> anyhow::Result<Self> {
        let port = free_port()?;
        let mut cmd = Command::new(root.join(".venv/bin/python"));
        cmd.arg("-I").arg(root.join("tools/parakeet_server.py")).args(["--port", &port.to_string()]);
        Ok(WhisperServer { server: Server::start(cmd, port, "parakeet")?, model: "parakeet-tdt-0.6b-v2 int8".into(), prompt: None })
    }

    pub fn with_prompt(mut self, prompt: Option<String>) -> Self {
        self.prompt = prompt;
        self
    }

    /// "auto", "parakeet", or a whisper.cpp model file name.
    pub fn named(root: &Path, name: &str) -> anyhow::Result<Self> {
        match name { "auto" => Self::best(root), "parakeet" => Self::parakeet(root), file => Self::start(root, file) }
    }
}

impl SttEngine for WhisperServer {
    fn name(&self) -> String {
        self.model.clone()
    }
    fn transcribe(&self, pcm: &[f32], cancel: &Cancel) -> anyhow::Result<Transcript> {
        const B: &str = "----docketvoice7f3a";
        let mut body = Vec::new();
        let mut fields = vec![("response_format", "verbose_json"), ("language", "en"), ("no_language_probabilities", "true"), ("temperature", "0.0")];
        if let Some(p) = self.prompt.as_deref() {
            fields.push(("prompt", p));
        }
        for (k, v) in fields {
            write!(body, "--{B}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n")?;
        }
        write!(body, "--{B}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"u.wav\"\r\nContent-Type: audio/wav\r\n\r\n")?;
        body.extend(crate::dsp::wav_bytes(pcm, 16000));
        write!(body, "\r\n--{B}--\r\n")?;
        let mut out = String::new();
        self.server.revive()?;
        http::request(self.server.port, "POST", "/inference", &format!("multipart/form-data; boundary={B}"), &body, Some(cancel))?
            .read_to_string(&mut out)?;
        let v: Value = serde_json::from_str(&out)?;
        let text = v["text"].as_str().ok_or_else(|| anyhow::anyhow!("no text in recognizer reply"))?;
        let words = v["segments"].as_array().into_iter().flatten().flat_map(|s| s["words"].as_array().into_iter().flatten())
            .filter_map(|w| Some((w["word"].as_str()?.to_string(), w["probability"].as_f64()?))).collect::<Vec<_>>();
        Ok(Transcript { text: clean_transcript(text), words: join_pieces(words) })
    }
}

/// whisper.cpp reports sub-word pieces (" L", "akh"); a word starts at a leading space and is as sure as its least sure piece.
fn join_pieces(pieces: Vec<(String, f64)>) -> Vec<(String, f64)> {
    let mut out: Vec<(String, f64)> = Vec::new();
    for (w, p) in pieces {
        match out.last_mut() {
            Some(last) if !w.starts_with(' ') && w.chars().all(char::is_alphanumeric) => {
                last.0.push_str(&w);
                last.1 = last.1.min(p);
            }
            _ => out.push((w, p)),
        }
    }
    out
}

/// Readings kept by exact audio: the words that decided the turn had ended are the words that are submitted, and the same
/// audio is not recognised again (V37).
pub struct Remembering<E> {
    engine: E,
    held: std::sync::Mutex<std::collections::VecDeque<(Vec<f32>, Transcript)>>,
}

const READINGS_HELD: usize = 4;

impl<E: SttEngine> Remembering<E> {
    pub fn new(engine: E) -> Self {
        Remembering { engine, held: Default::default() }
    }
}

impl<E: SttEngine> SttEngine for Remembering<E> {
    fn name(&self) -> String {
        self.engine.name()
    }
    fn transcribe(&self, pcm: &[f32], cancel: &Cancel) -> anyhow::Result<Transcript> {
        if let Some((_, t)) = self.held.lock().unwrap().iter().find(|(a, _)| a == pcm) {
            return Ok(t.clone());
        }
        let t = self.engine.transcribe(pcm, cancel)?;
        if !cancel.is_cancelled() {
            let mut held = self.held.lock().unwrap();
            held.push_back((pcm.to_vec(), t.clone()));
            if held.len() > READINGS_HELD {
                held.pop_front();
            }
        }
        Ok(t)
    }
}

/// One loaded recogniser serving two roles.
impl<T: SttEngine + ?Sized> SttEngine for std::sync::Arc<T> {
    fn name(&self) -> String {
        (**self).name()
    }
    fn transcribe(&self, pcm: &[f32], cancel: &Cancel) -> anyhow::Result<Transcript> {
        (**self).transcribe(pcm, cancel)
    }
}

/// Smart Turn: has the speaker finished? (tools/turn_server.py). Used only to wait longer, never to cut anyone off.
pub struct TurnModel(Server);

impl TurnModel {
    pub fn start(root: &Path) -> anyhow::Result<Self> {
        let port = free_port()?;
        let mut cmd = Command::new(root.join(".venv-kitten/bin/python"));
        cmd.arg("-I").arg(root.join("tools/turn_server.py")).args(["--port", &port.to_string()]);
        Ok(TurnModel(Server::start(cmd, port, "turn-model")?))
    }

    /// Probability that the utterance is complete.
    pub fn complete(&self, pcm: &[f32], cancel: &Cancel) -> anyhow::Result<f64> {
        const B: &str = "----docketturn";
        let mut body = format!("--{B}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"u.wav\"\r\n\r\n").into_bytes();
        body.extend(crate::dsp::wav_bytes(pcm, 16000));
        let mut out = String::new();
        self.0.revive()?;
        http::request(self.0.port, "POST", "/inference", &format!("multipart/form-data; boundary={B}"), &body, Some(cancel))?.read_to_string(&mut out)?;
        serde_json::from_str::<Value>(&out)?["complete"].as_f64().ok_or_else(|| anyhow::anyhow!("no probability from the turn model"))
    }
}

/// Removes non-speech annotations such as "[BLANK_AUDIO]" or "(keyboard clicking)".
pub fn clean_transcript(t: &str) -> String {
    let mut depth = 0i32;
    let mut out = String::new();
    for c in t.chars() {
        match c {
            '[' | '(' => depth += 1,
            ']' | ')' => depth = (depth - 1).max(0),
            _ if depth == 0 => out.push(c),
            _ => {}
        }
    }
    out.split_whitespace().collect::<Vec<_>>().join(" ")
}

/// Speaks through a local HTTP server using Pocket TTS's protocol: form POST /tts -> streaming 16-bit mono WAV.
/// Incremental recogniser for the text shown while someone is speaking (tools/stream_server.py). Never submitted.
pub struct StreamServer {
    server: Server,
}

impl StreamServer {
    /// None when the streaming model is not installed; the window re-decode is then used for previews.
    pub fn start(root: &Path) -> anyhow::Result<Option<Self>> {
        let installed = std::fs::read_dir(root.join("models/streaming")).map(|d| {
            d.flatten().any(|e| e.file_name().to_string_lossy().starts_with("sherpa-onnx-nemotron-speech-streaming-en-0.6b-"))
        });
        if !installed.unwrap_or(false) {
            return Ok(None);
        }
        let port = free_port()?;
        let mut cmd = Command::new(root.join(".venv-kivon/bin/python"));
        cmd.arg("-I").arg(root.join("tools/stream_server.py")).args(["--port", &port.to_string()]).current_dir(root);
        Ok(Some(StreamServer { server: Server::start(cmd, port, "streaming recognizer")? }))
    }

    /// Add newly captured 16 kHz audio to utterance `utterance` and return everything heard of it so far.
    pub fn feed(&self, utterance: u64, pcm: &[f32]) -> anyhow::Result<String> {
        let body: Vec<u8> = pcm.iter().flat_map(|x| ((x.clamp(-1.0, 1.0) * 32767.0) as i16).to_le_bytes()).collect();
        let mut reply = String::new();
        self.server.revive()?;
        http::request(self.server.port, "POST", &format!("/feed?utterance={utterance}"), "application/octet-stream", &body, None)?
            .read_to_string(&mut reply)?;
        Ok(serde_json::from_str::<Value>(&reply)?["text"].as_str().unwrap_or("").to_string())
    }
}

/// Evens out the engines' loudness (tools/tts_compare.py: Kitten -15.5, Pocket -21.4, Kokoro -22.2, Supertonic -26.5 dBFS),
/// so switching voice does not jump in volume. Samples are clamped after the gain.
fn level(kind: &str) -> f32 {
    match kind {
        "kitten-mini" => 0.5,
        "supertonic" => 1.6,
        _ => 1.0,
    }
}

/// Speaking rate is a real setting only where the engine's own synthesis takes one.
pub fn supports_rate(kind: &str) -> bool {
    matches!(kind, "kokoro" | "supertonic")
}

pub fn default_voice(kind: &str) -> &'static str {
    match kind {
        "kitten-mini" => "Eleanor",
        "kokoro" => "af_heart",
        "supertonic" => "F1",
        k if k.starts_with("chatterbox") => "builtin",
        _ => "george",
    }
}

pub struct HttpTts {
    gain: f32,
    server: Server,
    name: String,
    voice_field: Option<String>,
}

fn urlencode(s: &str) -> String {
    s.bytes()
        .map(|b| if b.is_ascii_alphanumeric() || b"-_.~".contains(&b) { (b as char).to_string() } else { format!("%{b:02X}") })
        .collect()
}

fn first_match(dir: &Path, pred: &dyn Fn(&str) -> bool) -> anyhow::Result<std::path::PathBuf> {
    std::fs::read_dir(dir)?.flatten().map(|e| e.path()).find(|p| p.file_name().and_then(|n| n.to_str()).map(pred).unwrap_or(false))
        .ok_or_else(|| anyhow::anyhow!("nothing matching in {}", dir.display()))
}

impl HttpTts {
    pub fn start(root: &Path, kind: &str, voice: &str, rate: f32) -> anyhow::Result<Self> {
        let port = free_port()?;
        let p = port.to_string();
        let (mut cmd, voice_field) = match kind {
            // The build the founder rated: pocket-tts 4.0.1 (Python), english_2026-10, predefined voice, config temperature.
            "pocket" => {
                let mut cmd = Command::new(root.join(".venv-pocket/bin/python"));
                cmd.env("HF_HOME", root.join("models/hf")).env("HF_HUB_OFFLINE", "1").env_remove("HF_TOKEN");
                cmd.args(["-I", "-m", "pocket_tts", "serve", "--host", "127.0.0.1", "--port", &p, "--language", "english_2026-10", "--default-voice", voice]);
                (cmd, None)
            }
            "pocket-rust" | "pocket-7m" => {
                let dir = first_match(&root.join("bin/pocket-rust"), &|n| n.starts_with("pocket-tts-"))?;
                let mut cmd = Command::new(dir.join("pocket-tts"));
                // Weights come from the local cache only; this home deliberately holds no credential.
                cmd.env("HF_HOME", root.join("models/hf")).env("HF_HUB_OFFLINE", "1").env_remove("HF_TOKEN");
                cmd.args(["serve", "--host", "127.0.0.1", "--port", &p]);
                if kind == "pocket-rust" {
                    // Release v4.0.1 pins a revision without this model's voices: pass the newer config and a local voice.
                    let py = first_match(&root.join(".venv-pocket/lib"), &|n| n.starts_with("python"))?;
                    let snaps = root.join("models/hf/hub/models--kyutai--pocket-tts-without-voice-cloning/snapshots");
                    let snap = first_match(&snaps, &|n| n.starts_with("a7056f5"))?;
                    cmd.arg("--config").arg(py.join("site-packages/pocket_tts/config/english_2026-10.yaml"));
                    cmd.arg("--default-voice").arg(snap.join(format!("languages/english_2026-10/embeddings/{voice}.safetensors")));
                    (cmd, None)
                } else {
                    cmd.args(["--language", "english_7m_2026-10", "--default-voice", voice]);
                    (cmd, Some(voice.to_string()))
                }
            }
            "kitten-mini" | "chatterbox-nano" | "chatterbox-turbo" => {
                let venv = if kind == "kitten-mini" { ".venv-kitten" } else { ".venv-cbox" };
                let mut cmd = Command::new(root.join(venv).join("bin/python"));
                cmd.env("HF_HOME", root.join("models/hf")).env("HF_HUB_OFFLINE", "1").env_remove("HF_TOKEN");
                cmd.arg("-I").arg(root.join("tools/voice_server.py")).args([kind, voice, "--port", &p]);
                (cmd, None)
            }
            "kokoro" => {
                let mut cmd = Command::new(root.join(".venv/bin/python"));
                cmd.arg("-I").arg(root.join("tools/kokoro_server.py")).args(["--port", &p, "--voice", voice, "--speed", &rate.to_string()]);
                (cmd, None)
            }
            "supertonic" => {
                let mut cmd = Command::new(root.join(".venv-supertonic/bin/python"));
                cmd.env("HF_HUB_OFFLINE", "1").env_remove("HF_TOKEN");
                cmd.arg("-I").arg(root.join("tools/supertonic_server.py")).args(["--port", &p, "--voice", voice, "--speed", &rate.to_string()]);
                (cmd, None)
            }
            other => anyhow::bail!("unknown tts engine {other} (supertonic|pocket|pocket-rust|pocket-7m|kokoro|kitten-mini|chatterbox-nano|chatterbox-turbo)"),
        };
        cmd.current_dir(root);
        Ok(HttpTts { server: Server::start(cmd, port, kind)?, name: format!("{kind} ({voice})"), voice_field, gain: level(kind) })
    }
}

impl TtsEngine for HttpTts {
    fn name(&self) -> String {
        self.name.clone()
    }
    fn rate(&self) -> u32 {
        24000
    }
    fn synthesize(&self, text: &str, cancel: &Cancel, sink: &mut dyn FnMut(&[f32]) -> bool) -> anyhow::Result<()> {
        let mut form = format!("text={}", urlencode(text));
        if let Some(v) = &self.voice_field {
            form += &format!("&voice_url={}", urlencode(v));
        }
        self.server.revive()?;
        let mut body = http::request(self.server.port, "POST", "/tts", "application/x-www-form-urlencoded", form.as_bytes(), Some(cancel))?;
        read_speech(&mut body, self.gain, cancel, sink)
    }
}

/// Where the samples begin in a WAV stream that must be 24 kHz mono 16-bit PCM; None until enough of it has arrived.
fn wav_data_start(x: &[u8]) -> anyhow::Result<Option<usize>> {
    if x.len() < 12 {
        return Ok(None);
    }
    anyhow::ensure!(&x[..4] == b"RIFF" && &x[8..12] == b"WAVE", "the speech engine did not send WAV audio");
    let (mut at, mut format_seen) = (12, false);
    loop {
        anyhow::ensure!(at < 64 * 1024, "the speech engine sent a WAV header with no samples");
        let Some(head) = x.get(at..at + 8) else { return Ok(None) };
        let size = u32::from_le_bytes(head[4..8].try_into()?) as usize;
        if &head[..4] == b"data" {
            anyhow::ensure!(format_seen, "the speech engine did not say what format its audio is");
            return Ok(Some(at + 8));
        }
        if &head[..4] == b"fmt " {
            let Some(f) = x.get(at + 8..at + 24) else { return Ok(None) };
            let two = |i: usize| u16::from_le_bytes([f[i], f[i + 1]]);
            let rate = u32::from_le_bytes(f[4..8].try_into()?);
            anyhow::ensure!(two(0) == 1 && two(2) == 1 && rate == 24000 && two(14) == 16,
                            "the speech engine sent audio in another format (type {}, {} channels, {rate} Hz, {} bits)", two(0), two(2), two(14));
            format_seen = true;
        }
        at = at.saturating_add(8 + size + (size & 1));
    }
}

/// Plays a speech engine's reply. An answer that breaks off, has another format or holds no sound is an error, never silently
/// "finished" (V20, V45).
fn read_speech(body: &mut dyn Read, gain: f32, cancel: &Cancel, sink: &mut dyn FnMut(&[f32]) -> bool) -> anyhow::Result<()> {
    let mut pending: Vec<u8> = Vec::new();
    let (mut header_done, mut sound) = (false, false);
    let mut buf = [0u8; 4096];
    loop {
        let n = match body.read(&mut buf) {
            Err(_) if cancel.is_cancelled() => return Ok(()),
            n => n?,
        };
        if cancel.is_cancelled() {
            return Ok(());
        }
        if n == 0 {
            anyhow::ensure!(sound, "the speech engine produced no sound");
            return Ok(());
        }
        pending.extend_from_slice(&buf[..n]);
        if !header_done {
            let Some(start) = wav_data_start(&pending)? else { continue };
            pending.drain(..start);
            header_done = true;
        }
        let even = pending.len() & !1;
        let pcm: Vec<f32> = pending[..even].chunks_exact(2).map(|b| i16::from_le_bytes([b[0], b[1]]) as f32 / 32768.0 * gain).map(|x| x.clamp(-1.0, 1.0)).collect();
        pending.drain(..even);
        sound |= !pcm.is_empty();
        if !pcm.is_empty() && !sink(&pcm) {
            return Ok(());
        }
    }
}

type LoadTts = Box<dyn Fn() -> anyhow::Result<Box<dyn TtsEngine>> + Send + Sync>;

/// A speaking voice loaded only when something is first to be said: with spoken replies off, voice works without one.
pub struct LazyTts {
    load: LoadTts,
    loaded: std::sync::Mutex<Option<std::sync::Arc<Box<dyn TtsEngine>>>>,
}

impl LazyTts {
    pub fn new(load: LoadTts) -> Self {
        LazyTts { load, loaded: Default::default() }
    }
}

impl TtsEngine for LazyTts {
    fn name(&self) -> String {
        "loaded when first needed".into()
    }
    fn rate(&self) -> u32 {
        24000
    }
    fn synthesize(&self, text: &str, cancel: &Cancel, sink: &mut dyn FnMut(&[f32]) -> bool) -> anyhow::Result<()> {
        let engine = {
            let mut loaded = self.loaded.lock().unwrap();
            match loaded.as_ref() {
                Some(e) => e.clone(),
                None => loaded.insert(std::sync::Arc::new((self.load)()?)).clone(),
            }
        };
        engine.synthesize(text, cancel, sink)
    }
}

const SYSTEM: &str = "You are the voice of a local assistant demo. Reply in plain spoken English, at most three short sentences, \
no markdown, no lists. You cannot see any of the user's documents here; if asked about their files or figures, say so.";

pub struct Ollama {
    model: String,
    reasoning: String,
}

impl Ollama {
    pub fn new(model: String, reasoning: String) -> Self {
        Self { model, reasoning }
    }

    /// The server's description of the model (not a generation). `None` when it cannot be had.
    fn show(&self, cancel: &Cancel) -> Option<Value> {
        let body = json!({"model": self.model}).to_string();
        let mut text = String::new();
        http::request(11434, "POST", "/api/show", "application/json", body.as_bytes(), Some(cancel)).ok()?.read_to_string(&mut text).ok()?;
        serde_json::from_str(&text).ok()
    }
}

/// A direct model call is made only when a number of them has been authorized and there is a ledger to count them in.
pub fn authorized_ledger(log: Option<std::ffi::OsString>, cap: Option<String>) -> anyhow::Result<(std::path::PathBuf, usize)> {
    match (log.filter(|l| !l.is_empty()), cap.and_then(|c| c.trim().parse().ok())) {
        (Some(log), Some(cap)) => Ok((log.into(), cap)),
        _ => anyhow::bail!("model calls are not authorized: set ALPHA_GEN_LOG (the ledger) and ALPHA_GEN_CAP (the number allowed)"),
    }
}

/// The same ledger the kernel and the worker write: one line before the request is made.
fn reserve(model: &str) -> anyhow::Result<()> {
    use std::io::Seek;
    let (log, cap) = authorized_ledger(std::env::var_os("ALPHA_GEN_LOG"), std::env::var("ALPHA_GEN_CAP").ok())?;
    let mut f = std::fs::OpenOptions::new().create(true).read(true).append(true).open(log)?;
    f.lock()?;
    let mut text = String::new();
    f.seek(std::io::SeekFrom::Start(0))?;
    f.read_to_string(&mut text)?;
    let used = text.lines().filter(|l| !l.trim().is_empty()).count();
    anyhow::ensure!(used < cap, "the generation cap is reached");
    let t = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)?.as_secs_f64();
    writeln!(f, "{}", json!({"n": used + 1, "t": t, "model": model, "by": "voice"}))?;
    Ok(())
}

impl Answerer for Ollama {
    fn answer(&self, history: &[(String, String)], question: &str, cancel: &Cancel, on: &mut dyn FnMut(Progress)) -> anyhow::Result<Outcome> {
        let mut messages = vec![json!({"role": "system", "content": SYSTEM})];
        for (q, a) in history {
            messages.push(json!({"role": "user", "content": q}));
            messages.push(json!({"role": "assistant", "content": a}));
        }
        messages.push(json!({"role": "user", "content": question}));
        let (think, room) = crate::settings::think(&self.model, self.show(cancel).as_ref(), &self.reasoning);
        let body = json!({"model": self.model, "messages": messages, "stream": true, "think": think, "keep_alive": "10m",
                          "options": {"num_predict": 220 + room, "num_ctx": 4096 + room}}).to_string();
        reserve(&self.model)?;
        let r = http::request(11434, "POST", "/api/chat", "application/json", body.as_bytes(), Some(cancel))?;
        for line in BufReader::new(r).lines() {
            let v: Value = serde_json::from_str(&line?)?;
            if cancel.is_cancelled() {
                break;
            }
            if let Some(e) = v["error"].as_str() {
                anyhow::bail!("ollama: {e}");
            }
            if let Some(t) = v["message"]["content"].as_str() {
                if !t.is_empty() {
                    on(Progress::Token(t));
                }
            }
            if v["done"].as_bool() == Some(true) {
                let tps = v["eval_count"].as_f64().zip(v["eval_duration"].as_f64()).map(|(c, d)| c / d * 1e9);
                return Ok(Outcome { meta: json!({"eval_count": v["eval_count"], "tok_per_s": tps}), verified: None, ..Default::default() });
            }
        }
        anyhow::ensure!(cancel.is_cancelled(), "ollama stream ended early");
        Ok(Outcome::default())
    }
}

#[cfg(test)]
mod stt_choice_tests {
    use super::*;

    #[test]
    fn model_calls_need_both_a_ledger_and_an_authorized_number() {
        assert!(authorized_ledger(None, None).is_err());
        assert!(authorized_ledger(Some("x.jsonl".into()), None).is_err());
        assert!(authorized_ledger(None, Some("3".into())).is_err());
        assert!(authorized_ledger(Some("x.jsonl".into()), Some("many".into())).is_err());
        assert_eq!(authorized_ledger(Some("x.jsonl".into()), Some("3".into())).unwrap().1, 3);
    }

    #[test]
    fn a_voice_that_is_not_needed_is_not_loaded() {
        use std::sync::atomic::{AtomicUsize, Ordering};
        struct Said;
        impl TtsEngine for Said {
            fn name(&self) -> String { "said".into() }
            fn rate(&self) -> u32 { 24000 }
            fn synthesize(&self, _: &str, _: &Cancel, sink: &mut dyn FnMut(&[f32]) -> bool) -> anyhow::Result<()> { sink(&[0.0]); Ok(()) }
        }
        let loads = std::sync::Arc::new(AtomicUsize::new(0));
        let count = loads.clone();
        let lazy = LazyTts::new(Box::new(move || match count.fetch_add(1, Ordering::SeqCst) {
            0 => anyhow::bail!("not installed yet"),
            _ => Ok(Box::new(Said) as Box<dyn TtsEngine>),
        }));
        assert_eq!(loads.load(Ordering::SeqCst), 0);
        let say = || lazy.synthesize("x", &Cancel::default(), &mut |_| true);
        assert!(say().is_err(), "a failed load is reported");
        say().unwrap();
        say().unwrap();
        assert_eq!(loads.load(Ordering::SeqCst), 2, "tried again, then kept");
    }

    #[test]
    fn the_client_and_the_helper_agree_on_the_credential_and_on_a_finished_reply() {
        let python = "/usr/bin/python3";
        if !Path::new(python).is_file() {
            return;
        }
        let script = r#"
import struct, sys
sys.path.insert(0, sys.argv[1]); import local_server as ls
head = b"RIFF\xff\xff\xff\xffWAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, 24000, 48000, 2, 16) + b"data\xff\xff\xff\xff"
class H(ls.Handler):
    def do_POST(self):
        body = self.body()
        if body is None: return
        def pieces():
            yield b"\x00\x01" * 100
            if body == b"fail": raise RuntimeError("synthesis failed")
        self.stream_audio(head, pieces())
class Quiet(ls.Server):
    def handle_error(self, *_): pass
Quiet(int(sys.argv[2]), H).serve_forever()
"#;
        let port = free_port().unwrap();
        let mut cmd = Command::new(python);
        cmd.args(["-I", "-B", "-c", script]).arg(concat!(env!("CARGO_MANIFEST_DIR"), "/../tools")).arg(port.to_string());
        let _server = Server::start(cmd, port, "stand-in voice").unwrap();
        let ask = |text: &[u8]| {
            let mut body = http::request(port, "POST", "/tts", "text/plain", text, None)?;
            let mut samples = 0;
            read_speech(&mut body, 1.0, &Cancel::default(), &mut |p| { samples += p.len(); true }).map(|()| samples)
        };
        assert_eq!(ask(b"hello").unwrap(), 100);
        assert!(ask(b"fail").is_err(), "a reply that broke off must not look finished");
        // Without the credential, as another program on this computer would ask.
        let mut other = std::net::TcpStream::connect(("127.0.0.1", port)).unwrap();
        other.write_all(b"POST /tts HTTP/1.1\r\nContent-Length: 1\r\nConnection: close\r\n\r\nx").unwrap();
        let mut status = String::new();
        BufReader::new(other).read_line(&mut status).unwrap();
        assert!(status.contains("403"), "{status}");
    }

    #[test]
    fn the_same_audio_is_recognised_once() {
        use std::sync::atomic::{AtomicUsize, Ordering};
        struct Counted(AtomicUsize);
        impl SttEngine for Counted {
            fn name(&self) -> String { "counted".into() }
            fn transcribe(&self, _: &[f32], _: &Cancel) -> anyhow::Result<Transcript> {
                Ok(Transcript { text: self.0.fetch_add(1, Ordering::SeqCst).to_string(), words: vec![] })
            }
        }
        let r = Remembering::new(Counted(AtomicUsize::new(0)));
        let read = |pcm: &[f32]| r.transcribe(pcm, &Cancel::default()).unwrap().text;
        assert_eq!((read(&[0.1]), read(&[0.1]), read(&[0.2])), ("0".into(), "0".into(), "1".into()));
        let cancelled = Cancel::default();
        cancelled.cancel();
        r.transcribe(&[0.3], &cancelled).unwrap();
        assert_eq!(read(&[0.3]), "3", "a cancelled reading is not kept");
    }

    #[test]
    fn recognition_threads_follow_the_processor() {
        assert_eq!((stt_threads(2, None), stt_threads(8, None), stt_threads(64, None)), (1, 6, 16));
        assert_eq!(stt_threads(8, Some("4".into())), 4);
        assert_eq!(stt_threads(8, Some("0".into())), 6);
    }

    #[test]
    fn speech_audio_is_checked_and_an_unfinished_reply_is_an_error() {
        let wav = |rate: u32, samples: &[u8]| {
            let mut w = b"RIFF\xff\xff\xff\xffWAVEfmt ".to_vec();
            w.extend([16u32.to_le_bytes().to_vec(), 1u16.to_le_bytes().to_vec(), 1u16.to_le_bytes().to_vec(), rate.to_le_bytes().to_vec(),
                      (rate * 2).to_le_bytes().to_vec(), 2u16.to_le_bytes().to_vec(), 16u16.to_le_bytes().to_vec(), b"data\xff\xff\xff\xff".to_vec()].concat());
            w.extend(samples);
            w
        };
        let play = |x: Vec<u8>| {
            let mut n = 0;
            read_speech(&mut &x[..], 1.0, &Cancel::default(), &mut |p| { n += p.len(); true }).map(|()| n)
        };
        assert_eq!(play(wav(24000, &[0, 1, 0, 1])).unwrap(), 2);
        assert!(play(wav(16000, &[0, 1])).is_err(), "wrong rate");
        assert!(play(wav(24000, &[])).is_err(), "no sound");
        assert!(play(b"an error page mentioning data here".to_vec()).is_err());
    }

    #[test]
    fn the_gpu_recogniser_needs_its_build_its_model_and_free_memory() {
        assert_eq!(gpu_stt_blocker(true, true, Some(3_000_000_000)), None);
        assert!(gpu_stt_blocker(false, true, Some(3_000_000_000)).is_some());
        assert!(gpu_stt_blocker(true, false, Some(3_000_000_000)).is_some());
        assert!(gpu_stt_blocker(true, true, Some(500_000_000)).is_some());
        assert!(gpu_stt_blocker(true, true, None).is_some());
    }
}
