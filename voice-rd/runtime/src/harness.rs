//! Parity and cancellation harnesses against the real daemon.
use std::io::{BufRead, Read};
use std::path::Path;
use std::sync::Arc;
use std::time::{Duration, Instant};

use serde_json::{json, Value};

use crate::dsp::{read_wav, wav_bytes};
use crate::measure::trim;
use crate::pipeline::{run_turn, Core, Input};

/// One case per stdin line: {"id", "text"} or {"id", "wav"}. One JSON result per stdout line.
pub fn batch(core: &Arc<Core>, audio_out: Option<&str>) -> anyhow::Result<()> {
    if let Some(d) = audio_out {
        std::fs::create_dir_all(d)?;
    }
    for line in std::io::stdin().lock().lines() {
        let case: Value = serde_json::from_str(&line?)?;
        let id = case["id"].as_str().unwrap_or("case").to_string();
        core.history.lock().unwrap().clear();
        core.awaiting.lock().unwrap().take();
        for t in case["history"].as_array().into_iter().flatten() {
            let s = |k: &str| t[k].as_str().unwrap_or("").to_string();
            core.history.lock().unwrap().push((s("question"), s("answer")));
        }
        if let Some(c) = &core.capture {
            c.lock().unwrap().clear();
        }
        let input = match case["wav"].as_str() {
            Some(p) => Input::Audio(trim(&read_wav(p, 16000)?), Instant::now()),
            None => Input::Text(case["text"].as_str().unwrap_or("").to_string()),
        };
        let turn = core.events.new_turn();
        let out = match run_turn(core, &turn, input, false) {
            Ok(v) => v,
            Err(e) => json!({"error": e.to_string()}),
        };
        core.player.flush();
        let mut row = json!({"id": id, "mode": if case["wav"].is_string() { "spoken" } else { "typed" }, "turn": out});
        if let (Some(dir), Some(c)) = (audio_out, &core.capture) {
            let pcm = c.lock().unwrap();
            if !pcm.is_empty() {
                let path = format!("{dir}/{id}_{}.wav", row["mode"].as_str().unwrap_or(""));
                std::fs::write(&path, wav_bytes(&pcm, core.tts.rate()))?;
                row["answer_audio"] = json!(path);
            }
        }
        println!("{row}");
    }
    Ok(())
}

fn children(of: u32) -> Vec<u32> {
    std::fs::read_dir("/proc").into_iter().flatten().flatten().filter_map(|e| {
        let pid: u32 = e.file_name().to_string_lossy().parse().ok()?;
        let stat = std::fs::read_to_string(e.path().join("stat")).ok()?;
        let after = &stat[stat.rfind(')')? + 2..];
        let ppid: u32 = after.split_whitespace().nth(1)?.parse().ok()?;
        (ppid == of && !after.starts_with('Z')).then_some(pid)
    }).collect()
}

fn gpu_busy() -> u32 {
    std::fs::read_dir("/sys/class/drm").into_iter().flatten().flatten()
        .filter_map(|e| std::fs::read_to_string(e.path().join("device/gpu_busy_percent")).ok()?.trim().parse().ok())
        .max().unwrap_or(0)
}

fn daemon_busy(socket: &Path) -> Option<bool> {
    let mut r = crate::http::unix_request(socket, "GET", "/v1/status", "application/json", b"", None).ok()?;
    let mut s = String::new();
    r.read_to_string(&mut s).ok()?;
    serde_json::from_str::<Value>(&s).ok()?["busy"].as_bool()
}

fn ms(d: Duration) -> f64 {
    (d.as_secs_f64() * 1e4).round() / 10.0
}

pub struct CancelCfg<'a> {
    pub socket: &'a Path,
    pub daemon_pid: u32,
    pub wav: &'a str,
    pub question: &'a str,
    pub compute_question: &'a str,
    pub follow_up: &'a str,
    pub repeats: usize,
}

/// Interrupt a real request at each stage and see what actually stops.
pub fn cancel_test(core: &Arc<Core>, cfg: CancelCfg) -> anyhow::Result<Value> {
    let speech = trim(&read_wav(cfg.wav, 16000)?);
    let mut rows = Vec::new();
    for rep in 0..cfg.repeats {
        for stage in ["recognition", "retrieval", "inference", "computation", "synthesis", "playback"] {
            core.history.lock().unwrap().clear();
            // Start from a warm, idle worker so the stage is reached the same way every time.
            let warm = core.events.new_turn();
            run_turn(core, &warm, Input::Text(cfg.follow_up.to_string()), false)?;
            let (tx, rx) = crossbeam_channel::unbounded();
            core.events.tap(Some(tx));
            let input = match stage {
                "recognition" => Input::Audio(speech.clone(), Instant::now()),
                "computation" => Input::Text(cfg.compute_question.to_string()),
                _ => Input::Text(cfg.question.to_string()),
            };
            let workers = children(cfg.daemon_pid);
            let turn = core.events.new_turn();
            let (c, t) = (core.clone(), turn.clone());
            let handle = std::thread::spawn(move || run_turn(&c, &t, input, false));
            let reached = match stage {
                "recognition" => {
                    std::thread::sleep(Duration::from_millis(150));
                    true
                }
                _ => {
                    let want = |k: &str, d: &Value| match stage {
                        "retrieval" => k == "phase" && d == "retrieving",
                        "inference" | "computation" => k == "phase" && d == "answering",
                        _ => k == "speak" && d["kind"] == "answer",
                    };
                    let until = Instant::now() + Duration::from_secs(120);
                    loop {
                        match rx.recv_deadline(until) {
                            Ok((id, k, d)) if id == turn.id && want(&k, &d) => break true,
                            Ok(_) => {}
                            Err(_) => break false,
                        }
                    }
                }
            };
            match stage {
                "inference" => std::thread::sleep(Duration::from_millis(700)),
                "computation" => std::thread::sleep(Duration::from_millis(300)),
                "playback" => {
                    while core.player.first_audible(turn.id).is_none() && !handle.is_finished() {
                        std::thread::sleep(Duration::from_millis(5));
                    }
                    std::thread::sleep(Duration::from_millis(600));
                }
                _ => {}
            }
            let finished_early = handle.is_finished();
            let gpu_before = gpu_busy();
            let at = Instant::now();
            core.events.cancel_turn(&turn);
            core.player.flush();
            let _ = handle.join();
            let stopped = ms(at.elapsed());
            while rx.try_recv().is_ok() {}
            let (mut idle, mut worker_gone, mut gpu_quiet, mut quiet_since) = (None, None, None, None::<Instant>);
            while at.elapsed() < Duration::from_secs(8) {
                if idle.is_none() && daemon_busy(cfg.socket) == Some(false) {
                    idle = Some(ms(at.elapsed()));
                }
                if worker_gone.is_none() && !workers.is_empty() {
                    let now = children(cfg.daemon_pid);
                    if workers.iter().all(|w| !now.contains(w)) {
                        worker_gone = Some(ms(at.elapsed()));
                    }
                }
                if gpu_busy() < 15 {
                    let since = *quiet_since.get_or_insert_with(Instant::now);
                    if gpu_quiet.is_none() && since.elapsed() > Duration::from_millis(500) {
                        gpu_quiet = Some(ms(since.duration_since(at)));
                    }
                } else {
                    quiet_since = None;
                }
                std::thread::sleep(Duration::from_millis(20));
            }
            // Anything the cancelled turn tries to say now would be a defect.
            let late = rx.try_iter().filter(|(id, k, _)| *id == turn.id && matches!(k.as_str(), "speak" | "result" | "token")).count();
            let queued = core.player.queued();
            let silence = core.player.flush_latency().map(ms); // read before the next turn resets it
            core.events.tap(None);
            let after = Instant::now();
            let next = core.events.new_turn();
            let v = run_turn(core, &next, Input::Text(cfg.follow_up.to_string()), false);
            rows.push(json!({
                "rep": rep, "stage": stage, "stage_reached": reached, "had_already_finished": finished_early,
                "playback_silence_ms": silence, "runtime_stopped_ms": stopped,
                "daemon_idle_ms": idle, "old_worker_gone_ms": worker_gone, "gpu_percent_at_cancel": gpu_before,
                "gpu_quiet_ms": gpu_quiet, "late_events_accepted": late, "samples_still_queued": queued,
                "next_question_total_ms": ms(after.elapsed()),
                "next_question_retries": v.as_ref().ok().map(|v| v["answerer"]["retries_while_busy"].clone()),
                "next_question_error": v.as_ref().err().map(|e| e.to_string()),
            }));
            eprintln!("{}", rows.last().unwrap());
        }
    }
    Ok(json!({"rows": rows}))
}
