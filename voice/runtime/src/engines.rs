//! Interchangeable speech-to-text, text-to-speech and answering engines.
use std::io::{BufRead, BufReader, Read, Write};
use std::path::Path;
use std::process::{Child, ChildStdin, ChildStdout, Command, Stdio};
use std::sync::Mutex;

use serde_json::{json, Value};

use docket_proto::api::{AskResult, Phase};

use crate::http;
use crate::proc::{die_with_parent, free_port, Server};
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
    /// What the recogniser delivered for the request about to be answered.
    fn heard(&self, _heard: Value) {}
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

impl WhisperServer {
    /// A whisper.cpp model file name. Turbo models run on the GPU build, everything else on the CPU build.
    pub fn start(root: &Path, model: &str) -> anyhow::Result<Self> {
        let gpu = model.contains("turbo");
        let port = free_port()?;
        let build = if gpu { "build/whisper.cpp/build-hip" } else { "build/whisper.cpp/build" };
        let mut cmd = Command::new(root.join(build).join("bin/whisper-server"));
        cmd.arg("-m").arg(root.join("models/whisper").join(model)).args(["-t", "16", "--host", "127.0.0.1", "--port", &port.to_string()]);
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
        if root.join("models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8/tokens.txt").is_file() {
            match Self::parakeet(root) {
                Ok(s) => return Ok(s),
                Err(e) => eprintln!("speech recognition: Parakeet failed to start ({e}); using small.en"),
            }
        }
        Self::start(root, CPU_STT)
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
        let mut body = http::request(self.server.port, "POST", "/tts", "application/x-www-form-urlencoded", form.as_bytes(), Some(cancel))?;
        let mut pending: Vec<u8> = Vec::new();
        let mut header_done = false;
        let mut buf = [0u8; 4096];
        loop {
            let n = body.read(&mut buf)?;
            if n == 0 || cancel.is_cancelled() {
                return Ok(());
            }
            pending.extend_from_slice(&buf[..n]);
            if !header_done {
                let Some(i) = pending.windows(4).position(|w| w == b"data") else { continue };
                if pending.len() < i + 8 {
                    continue;
                }
                pending.drain(..i + 8);
                header_done = true;
            }
            let even = pending.len() & !1;
            let pcm: Vec<f32> = pending[..even].chunks_exact(2).map(|b| i16::from_le_bytes([b[0], b[1]]) as f32 / 32768.0 * self.gain).map(|x| x.clamp(-1.0, 1.0)).collect();
            pending.drain(..even);
            if !pcm.is_empty() && !sink(&pcm) {
                return Ok(());
            }
        }
    }
}

const SYSTEM: &str = "You are the voice of a local assistant demo. Reply in plain spoken English, at most three short sentences, \
no markdown, no lists. You cannot see any of the user's documents here; if asked about their files or figures, say so.";

pub struct Ollama {
    pub model: String,
}

/// The same ledger the kernel and the worker write (ALPHA_GEN_LOG, ALPHA_GEN_CAP): one line before the request is made.
fn reserve(model: &str) -> anyhow::Result<()> {
    use std::io::{Read, Seek, Write};
    let cap: Option<usize> = std::env::var("ALPHA_GEN_CAP").ok().and_then(|c| c.parse().ok());
    let Some(log) = std::env::var_os("ALPHA_GEN_LOG") else {
        anyhow::ensure!(cap.is_none(), "a generation cap is set without a ledger");
        // The in-tree development ledger exists only in a development (debug) build. A release build carries no path of the
        // machine that built it; accounting there is the launcher's job (ALPHA_GEN_LOG).
        if !cfg!(debug_assertions) {
            return Ok(());
        }
        let log = concat!(env!("CARGO_MANIFEST_DIR"), "/../../../research/ledgers/docket-generations.jsonl");
        return append(std::fs::OpenOptions::new().create(true).read(true).append(true).open(log)?, None, model);
    };
    return append(std::fs::OpenOptions::new().create(true).read(true).append(true).open(log)?, cap, model);

    fn append(mut f: std::fs::File, cap: Option<usize>, model: &str) -> anyhow::Result<()> {
        f.lock()?;
        let mut text = String::new();
        f.seek(std::io::SeekFrom::Start(0))?;
        f.read_to_string(&mut text)?;
        let used = text.lines().filter(|l| !l.trim().is_empty()).count();
        anyhow::ensure!(cap.is_none_or(|c| used < c), "the generation cap is reached");
        let t = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH)?.as_secs_f64();
        writeln!(f, "{}", json!({"n": used + 1, "t": t, "model": model, "by": "voice"}))?;
        Ok(())
    }
}

impl Answerer for Ollama {
    fn answer(&self, history: &[(String, String)], question: &str, cancel: &Cancel, on: &mut dyn FnMut(Progress)) -> anyhow::Result<Outcome> {
        let mut messages = vec![json!({"role": "system", "content": SYSTEM})];
        for (q, a) in history {
            messages.push(json!({"role": "user", "content": q}));
            messages.push(json!({"role": "assistant", "content": a}));
        }
        messages.push(json!({"role": "user", "content": question}));
        let body = json!({"model": self.model, "messages": messages, "stream": true, "think": false, "keep_alive": "10m",
                          "options": {"num_predict": 220}}).to_string();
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

/// The Python normalizer/verifier, kept as the single implementation and driven over pipes.
pub struct Normalizer {
    io: Mutex<(Child, ChildStdin, BufReader<ChildStdout>)>,
}

impl Normalizer {
    pub fn start(root: &Path) -> anyhow::Result<Self> {
        let mut cmd = Command::new("python3");
        cmd.arg("-I").arg(root.join("tools/norm_worker.py")).stdin(Stdio::piped()).stdout(Stdio::piped());
        let mut child = die_with_parent(&mut cmd).spawn()?;
        let (i, o) = (child.stdin.take().unwrap(), child.stdout.take().unwrap());
        Ok(Normalizer { io: Mutex::new((child, i, BufReader::new(o))) })
    }
    pub fn call(&self, op: &str, text: &str) -> anyhow::Result<Value> {
        self.request(json!({"op": op, "text": text}))
    }
    pub fn request(&self, req: Value) -> anyhow::Result<Value> {
        let mut io = self.io.lock().unwrap();
        writeln!(io.1, "{req}")?;
        io.1.flush()?;
        let mut line = String::new();
        anyhow::ensure!(io.2.read_line(&mut line)? > 0, "normalizer exited");
        Ok(serde_json::from_str(&line)?)
    }
}

impl Drop for Normalizer {
    fn drop(&mut self) {
        let mut io = self.io.lock().unwrap();
        let _ = io.0.kill();
        let _ = io.0.wait();
    }
}

#[cfg(test)]
mod stt_choice_tests {
    use super::*;

    #[test]
    fn the_gpu_recogniser_needs_its_build_its_model_and_free_memory() {
        assert_eq!(gpu_stt_blocker(true, true, Some(3_000_000_000)), None);
        assert!(gpu_stt_blocker(false, true, Some(3_000_000_000)).is_some());
        assert!(gpu_stt_blocker(true, false, Some(3_000_000_000)).is_some());
        assert!(gpu_stt_blocker(true, true, Some(500_000_000)).is_some());
        assert!(gpu_stt_blocker(true, true, None).is_some());
    }
}
