//! Real-device measurements: end-to-end turns with injected speech, and loudspeaker-to-microphone echo.
use std::collections::HashMap;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde_json::{json, Value};

use crate::aec::Aec;
use crate::audio::{self, DeviceStats};
use crate::dsp::{dbfs, read_wav};
use crate::frontend::{Frame, FrontEnd, Heard, Listener};
use crate::pipeline::{run_turn, Core, Input};
use crate::vad::{EndpointCfg, Endpointer, Silero, WINDOW};

pub fn pctl(v: &[f64], p: f64) -> Value {
    if v.is_empty() {
        return Value::Null;
    }
    let mut s = v.to_vec();
    s.sort_by(|a, b| a.total_cmp(b));
    let k = (s.len() - 1) as f64 * p / 100.0;
    let (f, c) = (k.floor() as usize, k.ceil() as usize);
    json!(((s[f] + (s[c] - s[f]) * (k - f as f64)) * 10.0).round() / 10.0)
}

fn summary(v: &[f64]) -> Value {
    json!({"n": v.len(), "median": pctl(v, 50.0), "p95": pctl(v, 95.0), "max": pctl(v, 100.0)})
}

struct Proc {
    ticks: u64,
    rss_mb: f64,
}

/// CPU time and resident memory of the runtime, its children and Ollama, grouped by role.
fn sample() -> HashMap<String, Proc> {
    let me = std::process::id();
    let mut out: HashMap<String, Proc> = HashMap::new();
    for e in std::fs::read_dir("/proc").into_iter().flatten().flatten() {
        let Ok(pid) = e.file_name().to_string_lossy().parse::<u32>() else { continue };
        let Ok(stat) = std::fs::read_to_string(e.path().join("stat")) else { continue };
        let (Some(open), Some(close)) = (stat.find('('), stat.rfind(')')) else { continue };
        let comm = &stat[open + 1..close];
        let f: Vec<&str> = stat[close + 2..].split_whitespace().collect();
        let ppid: u32 = f[1].parse().unwrap_or(0);
        let role = if pid == me {
            "runtime"
        } else if ppid == me {
            comm
        } else if comm.starts_with("ollama") || comm.starts_with("llama") {
            "ollama"
        } else {
            continue;
        };
        let p = out.entry(role.to_string()).or_insert(Proc { ticks: 0, rss_mb: 0.0 });
        p.ticks += f[11].parse::<u64>().unwrap_or(0) + f[12].parse::<u64>().unwrap_or(0);
        p.rss_mb += f[21].parse::<f64>().unwrap_or(0.0) * 4096.0 / 1e6;
    }
    out
}

fn vram_mb() -> Option<f64> {
    std::fs::read_dir("/sys/class/drm").ok()?.flatten()
        .filter_map(|e| std::fs::read_to_string(e.path().join("device/mem_info_vram_used")).ok()?.trim().parse::<f64>().ok())
        .fold(None, |m: Option<f64>, v| Some(m.map_or(v / 1e6, |m| m.max(v / 1e6))))
}

/// Per-role (mean cores, first RSS, peak RSS, last RSS) sampled once a second.
struct Monitor {
    stop: Arc<AtomicBool>,
    rows: Arc<Mutex<Vec<(Instant, HashMap<String, Proc>, Option<f64>)>>>,
    handle: Option<std::thread::JoinHandle<()>>,
}

impl Monitor {
    fn start() -> Self {
        let stop = Arc::new(AtomicBool::new(false));
        let rows = Arc::new(Mutex::new(Vec::new()));
        let (s, r) = (stop.clone(), rows.clone());
        let handle = std::thread::spawn(move || {
            while !s.load(Ordering::Relaxed) {
                r.lock().unwrap().push((Instant::now(), sample(), vram_mb()));
                std::thread::sleep(Duration::from_secs(1));
            }
        });
        Monitor { stop, rows, handle: Some(handle) }
    }
    fn finish(mut self) -> Value {
        self.stop.store(true, Ordering::Relaxed);
        let _ = self.handle.take().unwrap().join();
        let rows = self.rows.lock().unwrap();
        let mut out = serde_json::Map::new();
        let Some(last) = rows.last() else { return Value::Null };
        for role in last.1.keys() {
            let seen: Vec<(Instant, &Proc)> = rows.iter().filter_map(|r| r.1.get(role).map(|p| (r.0, p))).collect();
            let (a, b) = (seen[0], seen[seen.len() - 1]);
            let secs = (b.0 - a.0).as_secs_f64().max(1e-3);
            let cores = b.1.ticks.saturating_sub(a.1.ticks) as f64 / 100.0 / secs;
            let peak = seen.iter().map(|s| s.1.rss_mb).fold(0.0, f64::max);
            out.insert(role.clone(), json!({"mean_cpu_cores": (cores * 100.0).round() / 100.0, "rss_mb_first": a.1.rss_mb.round(),
                                            "rss_mb_peak": peak.round(), "rss_mb_last": b.1.rss_mb.round()}));
        }
        let v: Vec<f64> = rows.iter().filter_map(|r| r.2).collect();
        out.insert("vram_mb".into(), json!({"first": v.first().map(|x| x.round()), "peak": v.iter().cloned().fold(0.0, f64::max).round()}));
        Value::Object(out)
    }
}

/// Drop leading and trailing near-silence so "end of speech" means what it says.
pub fn trim(x: &[f32]) -> Vec<f32> {
    let loud: Vec<usize> = x.chunks(160).enumerate().filter(|(_, c)| dbfs(c) > -45.0).map(|(i, _)| i).collect();
    match (loud.first(), loud.last()) {
        (Some(&a), Some(&b)) => x[a * 160..((b + 1) * 160).min(x.len())].to_vec(),
        _ => x.to_vec(),
    }
}

/// Feed a recording through VAD and endpointing at real-time pace, as a microphone would.
fn speak_into(vad: &mut Silero, audio: &[f32]) -> anyhow::Result<Option<(Vec<f32>, Instant, f64)>> {
    vad.reset();
    let mut ear = Listener::new(Endpointer::new(EndpointCfg::LISTEN), false);
    let silence = vec![0.0f32; 16000 * 2];
    let lead = &silence[..16000 / 2];
    let speech_end_sample = lead.len() + audio.len();
    let all: Vec<f32> = lead.iter().chain(audio).chain(&silence).copied().collect();
    let t0 = Instant::now();
    let mut ended = t0;
    for (i, w) in all.chunks_exact(WINDOW).enumerate() {
        let due = t0 + Duration::from_secs_f64(((i + 1) * WINDOW) as f64 / 16000.0);
        std::thread::sleep(due.saturating_duration_since(Instant::now()));
        if i * WINDOW < speech_end_sample {
            ended = due;
        }
        let frame = Frame { pcm: w.to_vec(), prob: vad.prob(w)?, captured: due, spot: vec![], spot2: vec![], echo_ok: true };
        if let Heard::Utterance(a, _) = ear.push(frame) {
            let endpoint_ms = Instant::now().saturating_duration_since(ended).as_secs_f64() * 1e3;
            return Ok(Some((a, ended, endpoint_ms)));
        }
    }
    Ok(None)
}

pub struct BenchCfg {
    pub wavs: Vec<String>,
    pub turns: usize,
    pub minutes: f64,
    pub interrupt_every: usize,
}

pub fn bench(core: &Arc<Core>, mut vad: Silero, cfg: BenchCfg) -> anyhow::Result<Value> {
    let audio: Vec<(String, Vec<f32>)> = cfg.wavs.iter().map(|p| Ok((p.clone(), trim(&read_wav(p, 16000)?)))).collect::<anyhow::Result<_>>()?;
    anyhow::ensure!(!audio.is_empty(), "no input recordings");
    let monitor = Monitor::start();
    let started = Instant::now();
    let mut series: HashMap<&str, Vec<f64>> = HashMap::new();
    let (mut rows, mut errors, mut missed, mut i) = (Vec::new(), 0u32, 0u32, 0usize);
    while (cfg.minutes == 0.0 && i < cfg.turns) || (cfg.minutes > 0.0 && started.elapsed().as_secs_f64() < cfg.minutes * 60.0) {
        let (name, pcm) = &audio[i % audio.len()];
        i += 1;
        // Independent turns: conversation history is not part of what is being timed.
        core.history.lock().unwrap().clear();
        let Some((utt, ended, endpoint_ms)) = speak_into(&mut vad, pcm)? else {
            missed += 1;
            continue;
        };
        let interrupt = cfg.interrupt_every > 0 && i % cfg.interrupt_every == 0;
        let turn = core.events.new_turn();
        let (c, t) = (core.clone(), turn.clone());
        let worker = std::thread::spawn(move || run_turn(&c, &t, Input::Audio(utt, ended), false));
        let mut cancel_row = Value::Null;
        if interrupt {
            while core.player.first_audible(turn.id).is_none() && !worker.is_finished() {
                std::thread::sleep(Duration::from_millis(5));
            }
            std::thread::sleep(Duration::from_millis(600));
            if !worker.is_finished() {
                let at = Instant::now();
                core.events.cancel_turn(&turn);
                core.player.flush();
                while !worker.is_finished() {
                    std::thread::sleep(Duration::from_millis(1));
                }
                let exit = at.elapsed().as_secs_f64() * 1e3;
                std::thread::sleep(Duration::from_millis(100));
                let silent = core.player.flush_latency().map(|d| d.as_secs_f64() * 1e3);
                series.entry("cancel_to_silence_ms").or_default().extend(silent);
                series.entry("cancel_to_workers_stopped_ms").or_default().push(exit);
                cancel_row = json!({"silence_ms": silent, "stopped_ms": exit});
            }
        }
        match worker.join().expect("turn thread panicked") {
            Ok(v) => {
                if cancel_row.is_null() {
                    series.entry("endpoint_ms").or_default().push(endpoint_ms);
                    for k in ["transcript", "llm_first_token", "first_sentence", "first_phase", "announcement_first_chunk", "result", "tts_first_chunk", "answer_queued_behind_ms", "first_audible"] {
                        series.entry(k).or_default().extend(v[k].as_f64());
                    }
                    series.entry("llm_tok_per_s").or_default().extend(v["answerer"]["tok_per_s"].as_f64());
                }
                rows.push(json!({"i": i, "wav": name, "endpoint_ms": endpoint_ms, "cancel": cancel_row, "turn": v}));
            }
            // A request closed by our own cancel reports an I/O error; that is the intended outcome.
            Err(_) if turn.cancel.is_cancelled() => rows.push(json!({"i": i, "wav": name, "cancel": cancel_row})),
            Err(e) => {
                errors += 1;
                rows.push(json!({"i": i, "wav": name, "error": e.to_string()}));
            }
        }
        std::thread::sleep(Duration::from_millis(250));
    }
    let st = &core.stats;
    let get = |a: &std::sync::atomic::AtomicU64| a.load(Ordering::Relaxed);
    let mut sum = serde_json::Map::new();
    for (k, v) in &series {
        sum.insert(k.to_string(), summary(v));
    }
    Ok(json!({
        "stt": core.stt.name(), "tts": core.tts.name(), "turns": i, "errors": errors, "not_endpointed": missed,
        "minutes": (started.elapsed().as_secs_f64() / 6.0).round() / 10.0,
        "latency_ms_from_end_of_speech_and_cancel": sum,
        "audio": {"playback_device_xruns": get(&st.playback_xruns), "stream_errors": get(&st.stream_errors),
                  "starvations": get(&st.starvations), "starved_ms": get(&st.starved_samples) as f64 * 1000.0 / core.player.rate as f64,
                  "device_output_latency_ms": get(&st.output_latency_us) as f64 / 1000.0},
        "stale_events_rejected": core.events.stale_rejected.load(Ordering::SeqCst),
        "resources": monitor.finish(),
        "turn_rows": rows,
    }))
}

/// Plays a recording on the real loudspeaker while capturing the real microphone, then replays the capture through
/// each canceller. Audio stays in memory unless `keep` names a directory.
pub fn echo(vad: Silero, wav: &str, gain: f32, input: Option<&str>, output: Option<&str>, keep: Option<&str>) -> anyhow::Result<Value> {
    let stats = Arc::new(DeviceStats::default());
    let (_out, player, far_rx) = audio::playback(output, gain, stats.clone())?;
    let (_in, mic_rx, mic_rate) = audio::capture(input, stats.clone())?;
    let play = read_wav(wav, player.rate)?;

    // (mic chunk, reference chunks that had arrived before it), in arrival order.
    let mut log: Vec<(Vec<f32>, Vec<Vec<f32>>)> = Vec::new();
    let record = |secs: Option<f64>, log: &mut Vec<(Vec<f32>, Vec<Vec<f32>>)>| -> anyhow::Result<()> {
        let t0 = Instant::now();
        while secs.map_or(!player.is_drained(), |s| t0.elapsed().as_secs_f64() < s) {
            let c = mic_rx.recv_timeout(Duration::from_secs(2)).map_err(|_| anyhow::anyhow!("microphone delivers no audio"))?;
            log.push((c.samples, far_rx.try_iter().collect()));
            anyhow::ensure!(t0.elapsed().as_secs() < 120, "playback did not finish");
        }
        Ok(())
    };
    record(Some(2.0), &mut log)?;
    let ambient_end = log.len();
    player.begin(1);
    let p2 = player.clone();
    let data = play.clone();
    let feeder = std::thread::spawn(move || {
        p2.push(1, &data);
        p2.close(1);
    });
    record(None, &mut log)?;
    let play_end = log.len();
    record(Some(0.8), &mut log)?;
    let _ = feeder.join();

    let delay_ms = ((stats.output_latency_us.load(Ordering::Relaxed) + stats.input_latency_us.load(Ordering::Relaxed)) / 1000) as i32;
    let mut results = serde_json::Map::new();
    let mut vad_slot = Some(vad);
    let mut raw_play = (0.0f64, 0.0f64, 0.0f64); // ambient dB, echo dB, reference dB
    for kind in ["none", "speex", "webrtc"] {
        let mut v = vad_slot.take().unwrap();
        v.reset();
        let mut fe = FrontEnd::new(mic_rate, player.rate, Aec::new(kind)?, delay_ms, v);
        let mut segs: [Vec<f32>; 2] = [vec![], vec![]]; // ambient, during playback
        let mut far16 = vec![];
        let mut barge = Endpointer::new(EndpointCfg::BARGE_IN);
        let (mut triggers, mut hot, mut frames_playing) = (0u32, 0u32, 0u32);
        let mut all = vec![];
        let mut rs = audio::To16k::new(player.rate);
        for (i, (mic, far)) in log.iter().enumerate() {
            for r in far {
                fe.reference(r);
                rs.push(r, &mut far16);
            }
            for f in fe.push(mic, Instant::now())? {
                all.extend(&f.pcm);
                if i < ambient_end {
                    segs[0].extend(&f.pcm);
                } else if i < play_end {
                    frames_playing += 1;
                    hot += (f.prob >= 0.5) as u32;
                    if barge.push(f.prob) == Some(crate::vad::Edge::Start) {
                        triggers += 1;
                    }
                    segs[1].extend(&f.pcm);
                }
            }
        }
        // Give the canceller two seconds to adapt before scoring.
        let settled = &segs[1][(16000 * 2).min(segs[1].len() / 2)..];
        if kind == "none" {
            raw_play = (dbfs(&segs[0]), dbfs(settled), dbfs(&far16));
        }
        let r1 = |x: f64| (x * 10.0).round() / 10.0;
        results.insert(kind.into(), json!({
            "playback_level_dbfs": r1(dbfs(settled)),
            "reduction_vs_raw_db": r1(raw_play.1 - dbfs(settled)),
            "speech_frames_during_playback_pct": r1(100.0 * hot as f64 / frames_playing.max(1) as f64),
            "false_barge_in_triggers": triggers,
        }));
        if let Some(dir) = keep {
            std::fs::create_dir_all(dir)?;
            std::fs::write(format!("{dir}/mic_{kind}.wav"), crate::dsp::wav_bytes(&all, 16000))?;
        }
        vad_slot = Some(fe.into_vad());
    }
    let echo_over_ambient = raw_play.1 - raw_play.0;
    Ok(json!({
        "gain": gain, "seconds_played": play.len() as f64 / player.rate as f64,
        "device_delay_ms": delay_ms,
        "ambient_dbfs": (raw_play.0 * 10.0).round() / 10.0,
        "echo_over_ambient_db": (echo_over_ambient * 10.0).round() / 10.0,
        "acoustic_coupling": if echo_over_ambient > 6.0 { "microphone clearly hears the loudspeaker" }
                             else { "little or none: canceller figures are not meaningful on this device setup" },
        "playback_device_xruns": stats.playback_xruns.load(Ordering::Relaxed),
        "cancellers": results,
    }))
}
