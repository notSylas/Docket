//! Simulated acoustic echo test (`aec-sim`): no microphone or loudspeaker is touched. The assistant's own speech (`--far`) is
//! delayed, attenuated and given a short reverberant tail to form what a microphone would pick up, a simulated user (`--near`)
//! starts talking part-way through, and the chosen canceller processes the mixture frame by frame exactly as the live front end does.
//! It reports how much of the echo is removed while only the assistant talks, and how much of the user's speech survives
//! while both talk. This is a SIMULATION: a real room, speakers and microphone have non-linear distortion and moving delays.
use serde_json::{json, Value};

use crate::aec::{Aec, FRAME};
use crate::dsp::{read_wav, rms, wav_bytes};

fn energy(x: &[f32]) -> f64 {
    x.iter().map(|v| (*v as f64).powi(2)).sum()
}

pub fn run(far_wav: &str, near_wav: &str, kind: &str, delay_ms: usize, echo_gain: f32, near_start_s: f32, out: Option<&str>) -> anyhow::Result<Value> {
    let far = read_wav(far_wav, 16000)?;
    let near_src = read_wav(near_wav, 16000)?;
    let n = far.len().max((near_start_s * 16000.0) as usize + near_src.len()) + 8000;
    let at = |v: &[f32], i: usize| v.get(i).copied().unwrap_or(0.0);
    let d = delay_ms * 16;
    // loudspeaker -> room -> microphone: direct path plus two decaying reflections
    let echo: Vec<f32> = (0..n).map(|i| {
        let g = |k: usize| if i >= k { at(&far, i - k) } else { 0.0 };
        echo_gain * (g(d) + 0.35 * g(d + 90) + 0.15 * g(d + 330))
    }).collect();
    let start = (near_start_s * 16000.0) as usize;
    let mut near = vec![0.0f32; n];
    for (i, v) in near_src.iter().enumerate() {
        if start + i < n {
            near[start + i] = *v;
        }
    }
    let mic: Vec<f32> = (0..n).map(|i| echo[i] + near[i]).collect();
    let mut aec = Aec::new(kind)?;
    let mut cleaned = Vec::with_capacity(n);
    let far_pad: Vec<f32> = (0..n).map(|i| at(&far, i)).collect();
    for (m, f) in mic.chunks_exact(FRAME).zip(far_pad.chunks_exact(FRAME)) {
        cleaned.extend(aec.process(m, f, delay_ms as i32));
    }
    let len = cleaned.len();
    // far-only region: after the filter has had 1 s to adapt, before the user starts
    let (a, b) = (16000usize.min(start), start.min(len));
    let erle = if b > a { 10.0 * (energy(&mic[a..b]) / energy(&cleaned[a..b]).max(1e-12)).log10() } else { f64::NAN };
    // double-talk region: while the assistant is still talking and the user is too
    let dt_end = (far.len()).min(start + near_src.len()).min(len);
    let (retention, residual_before, residual_after) = if dt_end > start {
        let (nr, _c, m, e) = (&near[start..dt_end], &cleaned[start..dt_end], &mic[start..dt_end], &echo[start..dt_end]);
        // how much of the near-end signal is in the output (scalar least squares), and how much is left over
        fn proj2(y: &[f32], nr: &[f32]) -> (f64, f64) { let a = y.iter().zip(nr).map(|(p, q)| *p as f64 * *q as f64).sum::<f64>() / energy(nr).max(1e-12); (a, y.iter().zip(nr).map(|(p, q)| (*p as f64 - a * *q as f64).powi(2)).sum::<f64>()) }
        let proj = |y: &[f32]| { let a = y.iter().zip(nr).map(|(p, q)| *p as f64 * *q as f64).sum::<f64>() / energy(nr).max(1e-12); (a, y.iter().zip(nr).map(|(p, q)| (*p as f64 - a * *q as f64).powi(2)).sum::<f64>()) };
        // The cancellers delay their output (one 10 ms frame); find that lag and compare the output against the near-end speech at it.
        let lag = (0..=480usize).max_by(|x, y| {
            let corr = |l: usize| cleaned[start + l..dt_end.min(len)].iter().zip(nr).map(|(p, q)| *p as f64 * *q as f64).sum::<f64>();
            corr(*x).partial_cmp(&corr(*y)).unwrap()
        }).unwrap_or(0);
        let hi = (dt_end + lag).min(len);
        let (c, nr) = (&cleaned[start + lag..hi], &nr[..hi - start - lag]);
        let (a_c, res_c) = proj2(c, nr);
        let (_, res_m) = proj(m);
        let res_c = res_c;
        let _ = e;
        (a_c, 10.0 * (res_m / energy(nr)).max(1e-12).log10(), 10.0 * (res_c / energy(nr).max(1e-12)).max(1e-12).log10())
    } else { (f64::NAN, f64::NAN, f64::NAN) };
    if let Some(dir) = out {
        std::fs::create_dir_all(dir)?;
        std::fs::write(format!("{dir}/mix.wav"), wav_bytes(&mic, 16000))?;
        std::fs::write(format!("{dir}/cleaned_{kind}.wav"), wav_bytes(&cleaned, 16000))?;
        std::fs::write(format!("{dir}/near_only.wav"), wav_bytes(&near, 16000))?;
    }
    Ok(json!({
        "canceller": kind, "simulated": true, "delay_ms": delay_ms, "echo_gain": echo_gain,
        "far_only_erle_db": (erle * 10.0).round() / 10.0,
        "near_end_retention": (retention * 100.0).round() / 100.0,
        "residual_vs_near_db_before": (residual_before * 10.0).round() / 10.0,
        "residual_vs_near_db_after": (residual_after * 10.0).round() / 10.0,
        "mic_rms": rms(&mic), "cleaned_rms": rms(&cleaned),
    }))
}
