//! The echo reference, placed where the canceller needs it: a little ahead of its echo in the microphone signal.
//!
//! Playback and capture are separate streams with their own buffering, so "what was handed to the loudspeaker" and "what the
//! microphone delivers" have no fixed relation. A plain queue between them drifted until the reference arrived 110-200 ms
//! AFTER its own echo, which no echo canceller can use (measured: about 1 dB of cancellation, "stop" never heard). Here the
//! reference is addressed by position and the position is corrected from the signals themselves.

const RATE: usize = 16000;
/// How far the echo should trail the reference handed to the canceller.
const LEAD: i64 = RATE as i64 / 25; // 40 ms
/// Re-align only when the error is larger than this: every jump makes the adaptive filter learn again.
const TOLERANCE: i64 = RATE as i64 * 3 / 100;
/// Largest offset searched either way.
const SEARCH: usize = RATE * 6 / 10;
const WINDOW: usize = RATE;
const EVERY: usize = RATE * 2 / 5;
const KEEP: usize = RATE * 4;
/// The correlation is computed on every 4th sample (averaged): 4 kHz is plenty to find a delay.
const DOWN: usize = 4;

#[derive(Default)]
pub struct EchoRef {
    far: Vec<f32>,
    /// Stream position of far[0].
    far_from: i64,
    near: Vec<f32>,
    /// Microphone samples taken so far.
    pos: i64,
    /// The reference for microphone sample i is far[i + offset].
    offset: Option<i64>,
    since: usize,
    candidate: Option<i64>,
    /// (times re-aligned, last measured echo delay behind the aligned reference in samples)
    pub aligned: u32,
    pub last_delay: i64,
}

fn down(x: &[f32]) -> Vec<f32> {
    x.chunks_exact(DOWN).map(|c| c.iter().sum::<f32>() / DOWN as f32).collect()
}

impl EchoRef {
    pub fn push(&mut self, played: &[f32]) {
        self.far.extend_from_slice(played);
        if self.far.len() > KEEP + RATE {
            let drop = self.far.len() - KEEP;
            self.far.drain(..drop);
            self.far_from += drop as i64;
        }
    }

    fn far_at(&self, i: i64) -> f32 {
        usize::try_from(i - self.far_from).ok().and_then(|k| self.far.get(k)).copied().unwrap_or(0.0)
    }

    /// The reference belonging to the next `near.len()` microphone samples.
    pub fn take(&mut self, near: &[f32]) -> Vec<f32> {
        // Until something is measured: the newest reference lines up with the newest microphone audio.
        let offset = *self.offset.get_or_insert(self.far_from + self.far.len() as i64 - self.pos - near.len() as i64);
        let out = (0..near.len() as i64).map(|k| self.far_at(self.pos + k + offset)).collect();
        self.pos += near.len() as i64;
        self.near.extend_from_slice(near);
        if self.near.len() > WINDOW {
            let drop = self.near.len() - WINDOW;
            self.near.drain(..drop);
        }
        self.since += near.len();
        if self.since >= EVERY && self.near.len() == WINDOW {
            self.since = 0;
            self.measure();
        }
        out
    }

    /// Where is the reference that best explains the microphone's last second?
    fn measure(&mut self) {
        let offset = self.offset.unwrap_or(0);
        let start = self.pos - WINDOW as i64;
        let span: Vec<f32> = (-(SEARCH as i64)..(WINDOW + SEARCH) as i64).map(|k| self.far_at(start + offset + k)).collect();
        let (n, f) = (down(&self.near), down(&span));
        let energy_n: f32 = n.iter().map(|x| x * x).sum();
        if energy_n < 1e-4 {
            return;
        }
        let lags = 2 * SEARCH / DOWN;
        let mut run: f32 = f[..n.len()].iter().map(|x| x * x).sum();
        let (mut best, mut at) = (0.0f32, 0usize);
        for lag in 0..=lags.min(f.len() - n.len()) {
            // A silent stretch of reference explains nothing.
            if run > n.len() as f32 * 1e-5 {
                let dot: f32 = n.iter().zip(&f[lag..]).map(|(a, b)| a * b).sum();
                let score = dot.abs() / (energy_n * run).sqrt();
                if score > best {
                    (best, at) = (score, lag);
                }
            }
            if lag + n.len() < f.len() {
                run = (run + f[lag + n.len()] * f[lag + n.len()] - f[lag] * f[lag]).max(0.0);
            }
        }
        if best < 0.15 {
            self.candidate = None;
            return;
        }
        // near[i] ~ far[i + offset + shift]; the echo trails the aligned reference by -shift.
        let delay = SEARCH as i64 - (at * DOWN) as i64;
        self.last_delay = delay;
        if (delay - LEAD).abs() <= TOLERANCE {
            self.candidate = None;
            return;
        }
        // Two measurements in a row must agree: a voice talking over the echo must not move the reference.
        let wanted = offset - delay + LEAD;
        // The very first placement is taken on one clear measurement: a reply can be only a few seconds old when "stop" comes.
        match self.candidate.or((self.aligned == 0 && best > 0.4).then_some(wanted)) {
            Some(c) if (c - wanted).abs() <= TOLERANCE => {
                self.offset = Some(wanted);
                self.aligned += 1;
                self.candidate = None;
            }
            _ => self.candidate = Some(wanted),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn noise(n: usize) -> Vec<f32> {
        let mut s = 7u32;
        (0..n).map(|_| { s = s.wrapping_mul(1664525).wrapping_add(1013904223); (s >> 16) as f32 / 65536.0 - 0.5 }).collect()
    }

    /// Whatever the two streams' buffering does, the reference ends up ahead of its echo by about LEAD.
    #[test]
    fn the_reference_is_brought_ahead_of_its_echo() {
        for (buffered, echo_delay) in [(0usize, 2400usize), (4800, 640), (3200, 5000)] {
            let far = noise(RATE * 6);
            let mut r = EchoRef::default();
            // the reference channel already holds `buffered` samples when capture starts
            r.push(&far[..buffered]);
            let mut fed = buffered;
            let mut errors = vec![];
            for i in (0..RATE * 5).step_by(160) {
                let upto = (i + 160 + buffered).min(far.len());
                r.push(&far[fed..upto]);
                fed = upto;
                let near: Vec<f32> = (i..i + 160).map(|k| if k >= echo_delay { 0.3 * far[k - echo_delay] } else { 0.0 }).collect();
                let got = r.take(&near);
                if i >= RATE * 4 && k_ok(i, echo_delay) {
                    let best = (0..RATE as i64 / 10).find(|d| {
                        let j = i as i64 - echo_delay as i64 + d;
                        j >= 0 && (got[0] - far[j as usize]).abs() < 1e-6 && (got[100] - far[j as usize + 100]).abs() < 1e-6
                    });
                    errors.push(best);
                }
            }
            let lead = errors.last().copied().flatten().unwrap_or_else(|| panic!("no alignment for {buffered}/{echo_delay}"));
            assert!((lead - LEAD).abs() <= TOLERANCE, "lead {lead} for {buffered}/{echo_delay} after {} moves", r.aligned);
        }
    }

    fn k_ok(i: usize, d: usize) -> bool {
        i > d
    }
}
