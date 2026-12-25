//! Echo cancellers over the system libraries. Frames are 10 ms of 16 kHz mono.
use std::ffi::c_void;
use std::os::raw::c_int;

pub const FRAME: usize = 160;

extern "C" {
    fn wa_new(gentle: c_int) -> *mut c_void;
    fn wa_process(h: *mut c_void, mic: *const i16, far: *const i16, out: *mut i16, delay_ms: c_int) -> c_int;
    fn wa_free(h: *mut c_void);
    fn speex_echo_state_init(frame: c_int, filter_len: c_int) -> *mut c_void;
    fn speex_echo_cancellation(st: *mut c_void, rec: *const i16, play: *const i16, out: *mut i16);
    fn speex_echo_ctl(st: *mut c_void, request: c_int, ptr: *mut c_void) -> c_int;
    fn speex_echo_state_destroy(st: *mut c_void);
    fn speex_preprocess_state_init(frame: c_int, rate: c_int) -> *mut c_void;
    fn speex_preprocess_run(st: *mut c_void, x: *mut i16) -> c_int;
    fn speex_preprocess_ctl(st: *mut c_void, request: c_int, ptr: *mut c_void) -> c_int;
    fn speex_preprocess_state_destroy(st: *mut c_void);
}

const SPEEX_ECHO_SET_SAMPLING_RATE: c_int = 24;
const SPEEX_PREPROCESS_SET_ECHO_STATE: c_int = 24;

pub enum Aec {
    None,
    /// `pre` is null for `speex-linear`: only the linear estimate of the echo is subtracted. Nothing is suppressed, so a voice
    /// talking over the echo survives, which is what the "stop" spotter needs (the suppressors removed it with the echo).
    Speex { echo: *mut c_void, pre: *mut c_void },
    WebRtc(*mut c_void),
}
// Each instance is owned and driven by exactly one thread.
unsafe impl Send for Aec {}

fn to_i16(x: &[f32]) -> [i16; FRAME] {
    let mut o = [0i16; FRAME];
    for (d, s) in o.iter_mut().zip(x) {
        *d = (s.clamp(-1.0, 1.0) * 32767.0) as i16;
    }
    o
}

impl Aec {
    pub fn new(kind: &str) -> anyhow::Result<Self> {
        Ok(match kind {
            "none" => Aec::None,
            "speex" | "speex-linear" => unsafe {
                // 250 ms tail covers device buffering plus the room.
                let echo = speex_echo_state_init(FRAME as c_int, 4000);
                let linear = kind == "speex-linear";
                let pre = if linear { std::ptr::null_mut() } else { speex_preprocess_state_init(FRAME as c_int, 16000) };
                anyhow::ensure!(!echo.is_null() && (linear || !pre.is_null()), "speexdsp init failed");
                let mut rate: c_int = 16000;
                speex_echo_ctl(echo, SPEEX_ECHO_SET_SAMPLING_RATE, &mut rate as *mut _ as *mut c_void);
                if !linear {
                    speex_preprocess_ctl(pre, SPEEX_PREPROCESS_SET_ECHO_STATE, echo);
                }
                Aec::Speex { echo, pre }
            },
            "webrtc" | "webrtc-low" => {
                let h = unsafe { wa_new((kind == "webrtc-low") as c_int) };
                anyhow::ensure!(!h.is_null(), "webrtc audio processing init failed");
                Aec::WebRtc(h)
            }
            other => anyhow::bail!("unknown echo canceller {other} (none|speex|speex-linear|webrtc|webrtc-low)"),
        })
    }

    /// `mic` and `far` must each hold FRAME samples.
    pub fn process(&mut self, mic: &[f32], far: &[f32], delay_ms: i32) -> Vec<f32> {
        self.cancel(mic, far, delay_ms).unwrap_or_else(|| mic.to_vec())
    }

    /// None when the canceller failed on this frame: what the microphone heard may then be our own voice.
    pub fn cancel(&mut self, mic: &[f32], far: &[f32], delay_ms: i32) -> Option<Vec<f32>> {
        let (m, f) = (to_i16(mic), to_i16(far));
        let mut out = [0i16; FRAME];
        match self {
            Aec::None => return Some(mic.to_vec()),
            Aec::Speex { echo, pre } => unsafe {
                speex_echo_cancellation(*echo, m.as_ptr(), f.as_ptr(), out.as_mut_ptr());
                if !pre.is_null() {
                    speex_preprocess_run(*pre, out.as_mut_ptr());
                }
            },
            Aec::WebRtc(h) => unsafe {
                if wa_process(*h, m.as_ptr(), f.as_ptr(), out.as_mut_ptr(), delay_ms) != 0 {
                    return None;
                }
            },
        }
        Some(out.iter().map(|&s| s as f32 / 32768.0).collect())
    }
}

/// Whether echo cancellation can be relied on. One failed frame makes it untrusted for a second.
#[derive(Default)]
pub struct EchoHealth {
    failed: Option<std::time::Instant>,
}

impl EchoHealth {
    pub fn note(&mut self, ok: bool, now: std::time::Instant) {
        if !ok {
            self.failed = Some(now);
        }
    }

    pub fn ok(&self, now: std::time::Instant) -> bool {
        self.failed.is_none_or(|t| now.saturating_duration_since(t) >= std::time::Duration::from_secs(1))
    }
}

impl Drop for Aec {
    fn drop(&mut self) {
        unsafe {
            match self {
                Aec::None => {}
                Aec::Speex { echo, pre } => {
                    if !pre.is_null() {
                        speex_preprocess_state_destroy(*pre);
                    }
                    speex_echo_state_destroy(*echo);
                }
                Aec::WebRtc(h) => wa_free(*h),
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_failing_canceller_is_not_trusted_until_it_recovers() {
        let (mut h, t) = (EchoHealth::default(), std::time::Instant::now());
        assert!(h.ok(t));
        h.note(false, t);
        h.note(true, t);
        assert!(!h.ok(t + std::time::Duration::from_millis(900)));
        assert!(h.ok(t + std::time::Duration::from_millis(1100)));
    }

    /// Synthetic echo (delayed, attenuated noise) must be reduced once the filter has adapted.
    #[test]
    fn both_cancellers_reduce_a_synthetic_echo() {
        let mut seed = 1u32;
        let far: Vec<f32> = (0..16000 * 8)
            .map(|_| {
                seed = seed.wrapping_mul(1664525).wrapping_add(1013904223);
                (seed >> 16) as f32 / 65536.0 - 0.5
            })
            .collect();
        let delay = 640; // 40 ms
        let mic: Vec<f32> = (0..far.len()).map(|i| if i >= delay { 0.3 * far[i - delay] } else { 0.0 }).collect();
        for kind in ["speex", "webrtc"] {
            let mut aec = Aec::new(kind).unwrap();
            let (mut before, mut after) = (0.0f64, 0.0f64);
            for (i, (m, f)) in mic.chunks_exact(FRAME).zip(far.chunks_exact(FRAME)).enumerate() {
                let o = aec.process(m, f, 40);
                if i > 500 {
                    before += m.iter().map(|x| (*x as f64).powi(2)).sum::<f64>();
                    after += o.iter().map(|x| (*x as f64).powi(2)).sum::<f64>();
                }
            }
            let erle = 10.0 * (before / after.max(1e-12)).log10();
            println!("{kind} synthetic ERLE {erle:.1} dB");
            assert!(erle > 10.0, "{kind} ERLE {erle}");
        }
    }
}
