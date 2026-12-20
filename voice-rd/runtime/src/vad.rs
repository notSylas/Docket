//! Silero VAD (the sherpa-onnx export: 512-sample windows at 16 kHz with h/c state) and endpoint detection.
use ort::session::Session;
use ort::value::Tensor;

pub const WINDOW: usize = 512; // 32 ms

/// About 1 s of quiet, after which the recurrent state is cleared (see tools/vad_state_check.py).
pub const RESET_QUIET_FRAMES: u32 = 31;

pub struct Silero {
    session: Session,
    h: Vec<f32>,
    c: Vec<f32>,
    quiet: u32,
}

fn err<E: std::fmt::Display>(e: E) -> anyhow::Error {
    anyhow::anyhow!("onnxruntime: {e}")
}

impl Silero {
    pub fn load(dylib: &str, model: &str) -> anyhow::Result<Self> {
        ort::init_from(dylib).commit().map_err(err)?;
        let session = Session::builder().map_err(err)?.with_intra_threads(1).map_err(err)?.commit_from_file(model).map_err(err)?;
        Ok(Silero { session, h: vec![0.0; 128], c: vec![0.0; 128], quiet: 0 })
    }

    pub fn reset(&mut self) {
        self.h.fill(0.0);
        self.c.fill(0.0);
        self.quiet = 0;
    }

    pub fn prob(&mut self, window: &[f32]) -> anyhow::Result<f32> {
        let x = Tensor::from_array(([1usize, WINDOW], window.to_vec())).map_err(err)?;
        let h = Tensor::from_array(([2usize, 1, 64], self.h.clone())).map_err(err)?;
        let c = Tensor::from_array(([2usize, 1, 64], self.c.clone())).map_err(err)?;
        let out = self.session.run(ort::inputs!["x" => x, "h" => h, "c" => c]).map_err(err)?;
        let p = out["prob"].try_extract_tensor::<f32>().map_err(err)?.1[0];
        self.h.copy_from_slice(out["new_h"].try_extract_tensor::<f32>().map_err(err)?.1);
        self.c.copy_from_slice(out["new_c"].try_extract_tensor::<f32>().map_err(err)?.1);
        drop(out);
        // Without this, state left by loud speech hides quieter speech for a long time afterwards.
        self.quiet = if p < 0.15 { self.quiet + 1 } else { 0 };
        if self.quiet >= RESET_QUIET_FRAMES {
            self.reset();
        }
        Ok(p)
    }
}

#[derive(Clone, Copy)]
pub struct EndpointCfg {
    pub start_prob: f32,
    pub start_frames: u32,
    pub end_prob: f32,
    pub end_frames: u32,
}

impl EndpointCfg {
    /// 64 ms of speech starts an utterance, ~700 ms of quiet ends it.
    pub const LISTEN: Self = EndpointCfg { start_prob: 0.5, start_frames: 2, end_prob: 0.35, end_frames: 22 };
    /// Stricter onset while our own voice is playing: 256 ms of confident speech.
    pub const BARGE_IN: Self = EndpointCfg { start_prob: 0.8, start_frames: 8, end_prob: 0.35, end_frames: 22 };
}

#[derive(Debug, PartialEq)]
pub enum Edge {
    Start,
    End,
}

pub struct Endpointer {
    pub cfg: EndpointCfg,
    pub speaking: bool,
    run: u32,
}

impl Endpointer {
    pub fn new(cfg: EndpointCfg) -> Self {
        Endpointer { cfg, speaking: false, run: 0 }
    }
    /// Quiet frames since the last voiced one, while an utterance is open.
    pub fn quiet_frames(&self) -> u32 {
        if self.speaking { self.run } else { 0 }
    }
    pub fn push(&mut self, p: f32) -> Option<Edge> {
        let counts = if self.speaking { p < self.cfg.end_prob } else { p >= self.cfg.start_prob };
        self.run = if counts { self.run + 1 } else { 0 };
        let need = if self.speaking { self.cfg.end_frames } else { self.cfg.start_frames };
        if self.run < need {
            return None;
        }
        self.run = 0;
        self.speaking = !self.speaking;
        Some(if self.speaking { Edge::Start } else { Edge::End })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn blips_are_ignored_and_pauses_do_not_end_an_utterance() {
        let mut e = Endpointer::new(EndpointCfg::LISTEN);
        assert_eq!(e.push(0.9), None);
        assert_eq!(e.push(0.1), None);
        assert_eq!(e.push(0.9), None);
        assert_eq!(e.push(0.9), Some(Edge::Start));
        for _ in 0..10 {
            assert_eq!(e.push(0.1), None);
        }
        assert_eq!(e.push(0.9), None);
        for _ in 0..21 {
            assert_eq!(e.push(0.1), None);
        }
        assert_eq!(e.push(0.1), Some(Edge::End));
    }
}
