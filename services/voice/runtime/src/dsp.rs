//! Streaming windowed-sinc resampler and small signal helpers.
use std::f64::consts::PI;

const HALF: usize = 16; // zero crossings on each side

pub struct Resampler {
    step: f64,   // input samples per output sample
    cutoff: f64, // relative to input Nyquist
    half: usize,
    buf: Vec<f32>,
    pos: f64,
}

impl Resampler {
    pub fn new(from: u32, to: u32) -> Self {
        let step = from as f64 / to as f64;
        let cutoff = if step > 1.0 { 0.95 / step } else { 0.95 };
        let half = (HALF as f64 / cutoff).ceil() as usize;
        Resampler { step, cutoff, half, buf: vec![0.0; half], pos: half as f64 }
    }

    pub fn push(&mut self, input: &[f32], out: &mut Vec<f32>) {
        if self.step == 1.0 {
            out.extend_from_slice(input);
            return;
        }
        self.buf.extend_from_slice(input);
        while self.pos + (self.half as f64) < self.buf.len() as f64 {
            let c = self.pos.floor() as usize;
            let (mut acc, mut norm) = (0.0f64, 0.0f64);
            for i in (c + 1 - self.half)..=(c + self.half) {
                let x = i as f64 - self.pos;
                let t = x * self.cutoff;
                let sinc = if t.abs() < 1e-9 { 1.0 } else { (PI * t).sin() / (PI * t) };
                let w = 0.5 + 0.5 * (PI * x / self.half as f64).cos();
                let h = sinc * w.max(0.0);
                acc += self.buf[i] as f64 * h;
                norm += h;
            }
            out.push((acc / norm) as f32);
            self.pos += self.step;
        }
        let drop = (self.pos.floor() as usize).saturating_sub(self.half);
        let drop = drop.min(self.buf.len());
        self.buf.drain(..drop);
        self.pos -= drop as f64;
    }

    /// Emit what is still held back by the filter delay.
    pub fn flush(&mut self, out: &mut Vec<f32>) {
        let tail = vec![0.0; self.half + 1];
        self.push(&tail, out);
    }
}

pub fn rms(x: &[f32]) -> f64 {
    if x.is_empty() {
        return 0.0;
    }
    (x.iter().map(|v| (*v as f64).powi(2)).sum::<f64>() / x.len() as f64).sqrt()
}

pub fn dbfs(x: &[f32]) -> f64 {
    20.0 * rms(x).max(1e-9).log10()
}

pub fn wav_bytes(samples: &[f32], rate: u32) -> Vec<u8> {
    let mut cur = std::io::Cursor::new(Vec::new());
    let spec = hound::WavSpec { channels: 1, sample_rate: rate, bits_per_sample: 16, sample_format: hound::SampleFormat::Int };
    {
        let mut w = hound::WavWriter::new(&mut cur, spec).expect("in-memory wav");
        for s in samples {
            w.write_sample((s.clamp(-1.0, 1.0) * 32767.0) as i16).expect("in-memory wav");
        }
        w.finalize().expect("in-memory wav");
    }
    cur.into_inner()
}

pub fn read_wav(path: &str, want_rate: u32) -> anyhow::Result<Vec<f32>> {
    let mut r = hound::WavReader::open(path)?;
    let spec = r.spec();
    let all: Vec<f32> = match spec.sample_format {
        hound::SampleFormat::Float => r.samples::<f32>().collect::<Result<_, _>>()?,
        hound::SampleFormat::Int => {
            let scale = (1u64 << (spec.bits_per_sample - 1)) as f32;
            r.samples::<i32>().map(|s| s.map(|v| v as f32 / scale)).collect::<Result<_, _>>()?
        }
    };
    let ch = spec.channels as usize;
    let mono: Vec<f32> = all.chunks_exact(ch).map(|c| c.iter().sum::<f32>() / ch as f32).collect();
    let mut rs = Resampler::new(spec.sample_rate, want_rate);
    let mut out = Vec::new();
    rs.push(&mono, &mut out);
    rs.flush(&mut out);
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn keeps_length_and_tone_across_chunks() {
        for (from, to) in [(48000u32, 16000u32), (24000, 48000), (44100, 16000)] {
            let x: Vec<f32> = (0..from).map(|i| (2.0 * PI * 440.0 * i as f64 / from as f64).sin() as f32).collect();
            let mut rs = Resampler::new(from, to);
            let mut y = Vec::new();
            for c in x.chunks(317) {
                rs.push(c, &mut y);
            }
            assert!((y.len() as i64 - to as i64).abs() < 100, "{from}->{to}: {}", y.len());
            let err = (1000..y.len() - 1000)
                .map(|i| (y[i] as f64 - (2.0 * PI * 440.0 * i as f64 / to as f64).sin()).abs())
                .fold(0.0, f64::max);
            assert!(err < 0.02, "{from}->{to}: max error {err}");
        }
    }
}
