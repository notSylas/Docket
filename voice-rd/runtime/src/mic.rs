//! Microphone selection and `mic`: what the runtime actually receives from the device.
use std::io::Write;
use std::process::Command;
use std::time::{Duration, Instant};

use serde_json::json;

use crate::audio::{self, DeviceStats};
use crate::dsp::{dbfs, wav_bytes};
use crate::frontend::{FrontEnd, Levels};

/// (name, description) of PulseAudio/PipeWire sources or sinks. Monitors are playback loopbacks, not microphones.
pub fn pulse_devices(kind: &str) -> anyhow::Result<Vec<(String, String)>> {
    let out = Command::new("pactl").args(["list", kind]).output()?;
    anyhow::ensure!(out.status.success(), "pactl list {kind} failed");
    let mut found: Vec<(String, String)> = Vec::new();
    for line in String::from_utf8_lossy(&out.stdout).lines() {
        let line = line.trim();
        if let Some(n) = line.strip_prefix("Name: ") {
            found.push((n.to_string(), String::new()));
        } else if let (Some(d), Some(last)) = (line.strip_prefix("Description: "), found.last_mut()) {
            last.1 = d.to_string();
        }
    }
    found.retain(|(n, _)| !n.ends_with(".monitor"));
    Ok(found)
}

/// Route this process to the named source or sink. Must run before any audio stream or helper thread exists.
pub fn select(kind: &str, var: &str, wanted: &str) -> anyhow::Result<String> {
    let w = wanted.to_lowercase();
    let all = pulse_devices(kind)?;
    let hits: Vec<_> = all.iter().filter(|(n, d)| n.to_lowercase().contains(&w) || d.to_lowercase().contains(&w)).collect();
    match hits.as_slice() {
        [(name, desc)] => {
            std::env::set_var(var, name);
            Ok(desc.clone())
        }
        _ => anyhow::bail!("{wanted:?} matches {} of the {kind}: {}", hits.len(),
                           all.iter().map(|(_, d)| d.as_str()).collect::<Vec<_>>().join(" | ")),
    }
}

/// One line that shows the input level; `score` is the speech detector's probability.
pub fn meter(db: f64, score: f32, note: &str) -> String {
    let filled = ((db + 70.0) / 70.0 * 30.0).clamp(0.0, 30.0) as usize;
    format!("\r[{}{}] {db:>4.0} dBFS speech {score:.2} {note:<14}", "#".repeat(filled), "-".repeat(30 - filled))
}

/// Capture for `seconds`, show the level, save device-rate and 16 kHz audio, and report what arrived.
pub fn diagnose(mut fe_of: impl FnMut(u32) -> FrontEnd, input: Option<&str>, seconds: f64, keep: Option<&str>) -> anyhow::Result<serde_json::Value> {
    let stats = std::sync::Arc::new(DeviceStats::default());
    let (stream, rx, rate) = audio::capture(input, stats.clone())?;
    let mut fe = fe_of(rate);
    let (mut raw, mut heard) = (Vec::new(), Vec::new());
    let (mut levels, mut chunks, mut sizes) = (Levels::default(), 0u64, std::collections::BTreeSet::new());
    let (mut shown, mut win_db, mut win_p) = (Instant::now(), -90.0f64, 0.0f32);
    let (mut speech_frames, mut zero_chunks, mut longest_gap) = (0u32, 0u64, Duration::ZERO);
    let started = Instant::now();
    let mut last = Instant::now();
    while started.elapsed().as_secs_f64() < seconds {
        let Ok(c) = rx.recv_timeout(Duration::from_secs(2)) else { break };
        if chunks > 0 {
            longest_gap = longest_gap.max(last.elapsed());
        }
        last = Instant::now();
        chunks += 1;
        sizes.insert(c.samples.len());
        zero_chunks += c.samples.iter().all(|&v| v == 0.0) as u64;
        raw.extend_from_slice(&c.samples);
        for f in fe.push(&c.samples, c.captured)? {
            levels.add(&f);
            speech_frames += (f.prob >= 0.5) as u32;
            win_db = win_db.max(dbfs(&f.pcm));
            win_p = win_p.max(f.prob);
            heard.extend_from_slice(&f.pcm);
        }
        if shown.elapsed() > Duration::from_millis(150) {
            print!("{}", meter(win_db, win_p, if win_p >= 0.5 { "SPEECH" } else { "" }));
            std::io::stdout().flush()?;
            (shown, win_db, win_p) = (Instant::now(), -90.0, 0.0);
        }
    }
    drop(stream);
    println!();
    let elapsed = started.elapsed().as_secs_f64();
    let raw_peak = raw.iter().fold(0.0f32, |m, v| m.max(v.abs()));
    if let Some(dir) = keep {
        std::fs::create_dir_all(dir)?;
        std::fs::write(format!("{dir}/device_{rate}.wav"), wav_bytes(&raw, rate))?;
        std::fs::write(format!("{dir}/model_16000.wav"), wav_bytes(&heard, 16000))?;
    }
    Ok(json!({"input": input.unwrap_or("default"), "pulse_source": std::env::var("PULSE_SOURCE").ok(), "device_rate": rate,
        "callbacks_per_s": (chunks as f64 / elapsed * 10.0).round() / 10.0, "chunk_sizes": sizes, "longest_gap_ms": longest_gap.as_millis() as u64,
        "samples_per_s": (raw.len() as f64 / elapsed).round(), "silent_chunks": zero_chunks, "device_peak": raw_peak,
        "dropped": stats.capture_dropped.load(std::sync::atomic::Ordering::Relaxed),
        "xruns": stats.capture_xruns.load(std::sync::atomic::Ordering::Relaxed),
        "after_resample": levels.json(), "speech_frames": speech_frames, "verdict": if speech_frames > 2 { "speech detected".to_string() } else { levels.explain() }}))
}
