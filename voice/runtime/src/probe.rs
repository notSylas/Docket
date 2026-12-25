//! Diagnostics for the desktop's Voice & Audio screen: `probe status | mic | speaker`, one JSON object per line on stdout.
//! The microphone is opened only by `mic`, for a few seconds; the recording is played back, transcribed here and never
//! written to disk. Nothing is sent to a language model.
use std::collections::HashMap;
use std::io::{Read, Write};
use std::path::Path;
use std::process::Command;
use std::sync::Arc;
use std::time::{Duration, Instant};

use serde_json::{json, Value};

use crate::audio::{self, DeviceStats, Player};
use crate::dsp::{dbfs, Resampler};
use crate::engines::{self, SttEngine, TtsEngine};
use crate::session::Cancel;

fn say(v: Value) {
    let mut out = std::io::stdout().lock();
    // The window has gone away: stop, which also closes the microphone.
    if writeln!(out, "{v}").and_then(|_| out.flush()).is_err() {
        std::process::exit(0);
    }
}

fn fail(code: &str, message: impl std::fmt::Display) {
    say(json!({"event": "error", "code": code, "message": message.to_string()}));
}

fn pactl(args: &[&str]) -> Option<String> {
    let out = Command::new("pactl").args(args).env("LC_ALL", "C").output().ok()?;
    out.status.success().then(|| String::from_utf8_lossy(&out.stdout).into_owned())
}

/// Sources or sinks with what the sound server says about them. Monitors are playback loopbacks, not microphones.
fn parse_devices(listing: &str, default: &str) -> Vec<Value> {
    let mut found: Vec<(String, String, bool)> = Vec::new();
    for line in listing.lines().map(str::trim) {
        if let Some(n) = line.strip_prefix("Name: ") {
            found.push((n.to_string(), String::new(), false));
        } else if let Some(last) = found.last_mut() {
            if let Some(d) = line.strip_prefix("Description: ") {
                last.1 = d.to_string();
            } else if line == "Mute: yes" {
                last.2 = true;
            }
        }
    }
    found.into_iter().filter(|(n, ..)| !n.ends_with(".monitor"))
        .map(|(n, d, muted)| json!({"default": n == default, "id": n, "name": d, "muted": muted}))
        .collect()
}

fn devices(kind: &str, default: &str) -> Option<Vec<Value>> {
    let listing = pactl(&["list", kind])?;
    Some(parse_devices(&listing, pactl(&[default]).unwrap_or_default().trim()))
}

fn ort_lib(root: &Path) -> String {
    std::env::var("ORT_DYLIB_PATH").unwrap_or_else(|_| root.join(".venv/lib/python3.12/site-packages/onnxruntime/capi/libonnxruntime.so.1.32.0").display().to_string())
}

fn components(root: &Path) -> Vec<Value> {
    let has = |p: &str| root.join(p).exists();
    let gpu = has("build/whisper.cpp/build-hip/bin/whisper-server") && has(&format!("models/whisper/{}", engines::GPU_STT));
    let parakeet = has("models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8/tokens.txt") && has(".venv/bin/python");
    let small = has("build/whisper.cpp/build/bin/whisper-server") && has(&format!("models/whisper/{}", engines::CPU_STT));
    let item = |id: &str, title: &str, ok: bool, missing: &str| json!({"id": id, "title": title, "ok": ok, "detail": if ok { "" } else { missing }});
    vec![
        item("vad", "Speech detector", has("models/silero_vad.onnx") && Path::new(&ort_lib(root)).exists(), "models/silero_vad.onnx or ONNX Runtime is missing"),
        item("stt", "Speech recognition", gpu || parakeet || small, "no recognition model is installed (whisper.cpp or Parakeet)"),
        item("check", "Second recogniser (wake phrase)", parakeet || small, "the Parakeet model is missing"),
        item("tts", "Speaking voice", has(".venv-supertonic/bin/python") && has("tools/supertonic_server.py"), "the Supertonic voice is not installed"),
    ]
}

/// Route the streams opened next to the chosen device; "pulse" is the ALSA device that honours the choice.
fn choose(opts: &HashMap<String, String>, key: &str, kind: &str, var: &str) -> anyhow::Result<Option<&'static str>> {
    match opts.get(key) {
        None => Ok(None),
        Some(id) => {
            let list = pactl(&["list", "short", kind]).ok_or_else(|| anyhow::anyhow!("The sound server is not answering."))?;
            anyhow::ensure!(list.lines().any(|l| l.split('\t').nth(1) == Some(id.as_str())), "The selected device is not connected.");
            std::env::set_var(var, id);
            Ok(Some("pulse"))
        }
    }
}

fn level(pcm: &[f32]) {
    say(json!({"event": "level", "db": dbfs(pcm).round()}));
}

/// Play mono audio at `rate` to the end, reporting the level that reaches the loudspeaker.
fn play(player: &Player, turn: u64, pcm: &[f32], rate: u32) {
    let mut out = Vec::new();
    Resampler::new(rate, player.rate).push(pcm, &mut out);
    player.begin(turn);
    player.push(turn, &out);
    player.close(turn);
    let end = Instant::now() + Duration::from_secs_f64(pcm.len() as f64 / rate as f64 + 3.0);
    while !player.is_drained() && Instant::now() < end {
        say(json!({"event": "output", "db": (20.0 * player.level().max(1e-5).log10()).round()}));
        std::thread::sleep(Duration::from_millis(70));
    }
    std::thread::sleep(Duration::from_millis(250));
}

fn mic(root: &Path, opts: &HashMap<String, String>, gain: f32) -> anyhow::Result<()> {
    let seconds: f64 = opts.get("seconds").and_then(|s| s.parse().ok()).unwrap_or(4.0f64).clamp(1.0, 10.0);
    let input = choose(opts, "mic", "sources", "PULSE_SOURCE")?;
    let output = choose(opts, "speaker", "sinks", "PULSE_SINK")?;
    let stats = Arc::new(DeviceStats::default());
    let (stream, rx, rate) = match audio::capture(input, stats.clone()) {
        Ok(c) => c,
        Err(e) => return Ok(fail("microphone_unavailable", format!("The microphone could not be opened: {e}"))),
    };
    let (mut raw, mut window, mut started) = (Vec::new(), Vec::new(), None::<Instant>);
    while started.map_or(true, |t| t.elapsed().as_secs_f64() < seconds) {
        let Ok(c) = rx.recv_timeout(Duration::from_secs(2)) else {
            return Ok(fail("no_audio", "No audio arrived from the microphone. It may be disconnected or in exclusive use."));
        };
        if started.is_none() {
            started = Some(Instant::now());
            say(json!({"event": "recording", "seconds": seconds}));
        }
        window.extend_from_slice(&c.samples);
        raw.extend_from_slice(&c.samples);
        if window.len() >= rate as usize / 15 {
            level(&window);
            window.clear();
        }
    }
    drop(stream);
    let peak = raw.iter().fold(0.0f32, |m, v| m.max(v.abs()));
    if peak < 1e-4 {
        return Ok(fail("silent", "The recording is pure silence: the microphone is muted, or the wrong one is selected."));
    }
    let loudest = raw.chunks(rate as usize / 30).map(dbfs).fold(-90.0, f64::max);
    say(json!({"event": "recorded", "loudest_db": loudest.round(), "quiet": loudest < -48.0}));
    match audio::playback(output, gain, stats) {
        Ok((_stream, player, _reference)) => {
            say(json!({"event": "playing"}));
            play(&player, 1, &raw, rate);
        }
        Err(e) => fail("speaker_unavailable", format!("The recording could not be played: {e}")),
    }
    say(json!({"event": "transcribing"}));
    let mut pcm = Vec::new();
    Resampler::new(rate, 16000).push(&raw, &mut pcm);
    match engines::WhisperServer::named(root, "auto").and_then(|s| s.transcribe(&pcm, &Cancel::default())) {
        Ok(t) => {
            let text = if crate::pipeline::is_known_hallucination(&t.text) { String::new() } else { t.text };
            say(json!({"event": "transcript", "text": text}));
        }
        Err(e) => fail("model_missing", format!("Speech recognition could not run: {e}")),
    }
    Ok(())
}

fn speaker(root: &Path, opts: &HashMap<String, String>, gain: f32) -> anyhow::Result<()> {
    let output = choose(opts, "speaker", "sinks", "PULSE_SINK")?;
    let (_stream, player, _reference) = match audio::playback(output, gain, Arc::new(DeviceStats::default())) {
        Ok(p) => p,
        Err(e) => return Ok(fail("speaker_unavailable", format!("The loudspeaker could not be opened: {e}"))),
    };
    say(json!({"event": "playing", "what": "tone"}));
    let tone: Vec<f32> = (0..12000).map(|i| {
        let fade = (i.min(12000 - i) as f32 / 600.0).min(1.0);
        (i as f32 * 660.0 * std::f32::consts::TAU / 24000.0).sin() * 0.2 * fade
    }).collect();
    play(&player, 1, &tone, 24000);
    say(json!({"event": "synthesising"}));
    let voice = || -> anyhow::Result<(Vec<f32>, u32)> {
        let tts = engines::HttpTts::start(root, "supertonic", "F1", 1.0)?;
        let mut pcm = Vec::new();
        tts.synthesize("This is Kivon. If you can hear this sentence, speech output works.", &Cancel::default(), &mut |part| {
            pcm.extend_from_slice(part);
            true
        })?;
        anyhow::ensure!(!pcm.is_empty(), "the voice produced no audio");
        Ok((pcm, tts.rate()))
    };
    match voice() {
        Ok((pcm, rate)) => {
            say(json!({"event": "playing", "what": "voice"}));
            play(&player, 2, &pcm, rate);
        }
        Err(e) => fail("tts_unavailable", format!("The speaking voice could not run: {e}")),
    }
    Ok(())
}

pub fn run(root: &Path, what: &str, opts: &HashMap<String, String>, gain: f32) -> anyhow::Result<()> {
    if what == "status" {
        let mics = devices("sources", "get-default-source");
        say(json!({"event": "status", "audio_server": mics.is_some(), "microphones": mics.unwrap_or_default(),
                   "speakers": devices("sinks", "get-default-sink").unwrap_or_default(), "components": components(root)}));
        return Ok(());
    }
    // The desktop holds our standard input open; when it closes (the window quit), so do the microphone and speaker.
    std::thread::spawn(|| {
        let mut sink = [0u8; 64];
        while std::io::stdin().read(&mut sink).is_ok_and(|n| n > 0) {}
        std::process::exit(0);
    });
    let result = match what {
        "mic" => mic(root, opts, gain),
        "speaker" => speaker(root, opts, gain),
        _ => anyhow::bail!("probe is status, mic or speaker"),
    };
    if let Err(e) = result {
        fail("device_unavailable", e);
    }
    say(json!({"event": "done"}));
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn monitors_are_not_microphones_and_mute_and_default_are_read() {
        let text = "Source #1\n\tName: a.monitor\n\tDescription: Loopback\nSource #2\n\tName: usb\n\tDescription: USB Mic\n\tMute: yes\n";
        assert_eq!(parse_devices(text, "usb"), vec![json!({"id": "usb", "name": "USB Mic", "muted": true, "default": true})]);
    }
}
