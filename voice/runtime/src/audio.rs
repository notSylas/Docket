//! CPAL capture and playback with bounded buffers.
use std::collections::VecDeque;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Condvar, Mutex};
use std::time::{Duration, Instant};

use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
use cpal::{FromSample, Sample, SampleFormat, SizedSample};
use crossbeam_channel::{bounded, Receiver, Sender};

use crate::dsp::Resampler;

#[derive(Default)]
pub struct DeviceStats {
    pub capture_dropped: AtomicU64,
    pub capture_xruns: AtomicU64,
    pub playback_xruns: AtomicU64,
    pub stream_errors: AtomicU64,
    /// The application queue ran dry while a reply was still being produced.
    pub starvations: AtomicU64,
    pub starved_samples: AtomicU64,
    pub input_latency_us: AtomicU64,
    pub output_latency_us: AtomicU64,
}

/// This many stream errors (not xruns) means a stream is not coming back.
pub const FAILED_STREAM: u64 = 100;

pub struct Chunk {
    pub samples: Vec<f32>, // mono, device rate
    pub captured: Instant,
}

#[derive(Default)]
struct PlayState {
    queue: VecDeque<f32>,
    turn: u64,
    open: bool,
    started: bool,
    starving: bool,
    first_audible: Option<(u64, Instant)>,
    silent_at: Option<Instant>,
    flush_requested: Option<Instant>,
    /// Run lengths of the queue, front first, with whether each run is uninterruptible. Always sums to `queue.len()`.
    runs: VecDeque<(usize, bool)>,
    /// The turn these two counts belong to: samples queued for it, and samples the device has taken.
    counted: u64,
    pushed: u64,
    played: u64,
    /// `played` when the turn was flushed: what plays on after that is not the reply being heard.
    cut: Option<u64>,
    /// The turn before, and how much of it was heard.
    before: (u64, u64),
}

impl PlayState {
    fn add_run(&mut self, len: usize, protected: bool) {
        self.pushed += len as u64;
        if len == 0 {
            return;
        }
        match self.runs.back_mut() {
            Some((n, p)) if *p == protected => *n += len,
            _ => self.runs.push_back((len, protected)),
        }
    }

    fn consumed(&mut self, mut n: usize) {
        while n > 0 {
            let Some((len, _)) = self.runs.front_mut() else { return };
            if *len > n {
                *len -= n;
                return;
            }
            n -= *len;
            self.runs.pop_front();
        }
    }

    /// Drop everything except uninterruptible audio (pipecat's `UninterruptibleFrame` idea): an approval prompt that
    /// has begun is heard in full, whatever the person does next. Returns the samples kept.
    fn drop_interruptible(&mut self) -> usize {
        let old: Vec<f32> = self.queue.drain(..).collect();
        let mut at = 0;
        let mut kept = VecDeque::new();
        for (len, protected) in self.runs.drain(..) {
            if protected {
                self.queue.extend(&old[at..at + len]);
                kept.push_back((len, true));
            }
            at += len;
        }
        self.runs = kept;
        self.queue.len()
    }
}

pub struct Player {
    state: Mutex<PlayState>,
    space: Condvar,
    pub rate: u32,
    cap: usize,
    prebuffer: usize,
    ducked: std::sync::atomic::AtomicBool,
    /// RMS of the last callback's audio, as f32 bits: what the loudspeaker is actually receiving.
    level: std::sync::atomic::AtomicU32,
    stops: std::sync::atomic::AtomicU64,
}

impl Player {
    pub fn new(rate: u32) -> Self {
        Player {
            state: Mutex::new(PlayState::default()),
            space: Condvar::new(),
            rate,
            cap: rate as usize * 30,
            prebuffer: rate as usize / 10,
            ducked: Default::default(),
            level: Default::default(),
            stops: Default::default(),
        }
    }

    /// How many times everything has been stopped. Audio prepared before a stop must not be queued after it.
    pub fn stops(&self) -> u64 {
        self.stops.load(Ordering::SeqCst)
    }

    /// RMS of what was last handed to the loudspeaker (0 when silent).
    pub fn level(&self) -> f32 {
        f32::from_bits(self.level.load(Ordering::Relaxed))
    }

    /// Lower the volume while it is not yet clear whether someone is interrupting.
    pub fn duck(&self, on: bool) {
        self.ducked.store(on, std::sync::atomic::Ordering::Relaxed);
    }

    pub fn begin(&self, turn: u64) {
        self.duck(false);
        let mut s = self.state.lock().unwrap();
        // Only uninterruptible audio from an earlier turn plays on into this one.
        let before = (s.counted, s.cut.unwrap_or(s.played));
        let mut next = PlayState { turn, open: true, counted: turn, before, ..Default::default() };
        let kept = std::mem::take(&mut s.queue);
        let runs = std::mem::take(&mut s.runs);
        let mut at = 0;
        for (len, protected) in runs {
            if protected {
                next.queue.extend(&kept.range(at..at + len).copied().collect::<Vec<_>>());
                next.add_run(len, true);
            }
            at += len;
        }
        next.started = s.started && !next.queue.is_empty();
        *s = next;
        self.space.notify_all();
    }

    /// Queue audio that survives `flush` and `begin`: an approval prompt. Accepted whichever turn is playing, because
    /// it was produced for a turn that may since have been interrupted; the caller decides whether it is still wanted.
    /// `stops` is what `stops()` said when the audio was asked for.
    pub fn push_protected(&self, samples: &[f32], stops: u64) {
        let mut s = self.state.lock().unwrap();
        // Read under the lock that `flush_all` holds while it counts, so a stop cannot fall between the two.
        if self.stops() != stops {
            return;
        }
        s.queue.extend(samples);
        s.add_run(samples.len(), true);
        s.open = true;
    }

    /// Samples of uninterruptible audio still waiting.
    pub fn protected_queued(&self) -> usize {
        self.state.lock().unwrap().runs.iter().filter(|r| r.1).map(|r| r.0).sum()
    }

    /// Blocks while the buffer is full. Returns false (audio discarded) if `turn` is no longer the playing one.
    pub fn push(&self, turn: u64, samples: &[f32]) -> bool {
        let mut s = self.state.lock().unwrap();
        for part in samples.chunks(4096) {
            while s.turn == turn && s.queue.len() + part.len() > self.cap {
                s = self.space.wait_timeout(s, Duration::from_millis(50)).unwrap().0;
            }
            if s.turn != turn {
                return false;
            }
            s.queue.extend(part);
            s.add_run(part.len(), false);
            s.open = true;
        }
        s.turn == turn
    }

    /// Samples waiting to be played.
    pub fn queued(&self) -> usize {
        self.state.lock().unwrap().queue.len()
    }

    /// Where the next audio of `turn` will start, counted from the turn's beginning.
    pub fn pushed(&self, turn: u64) -> u64 {
        let s = self.state.lock().unwrap();
        if s.counted == turn { s.pushed } else { 0 }
    }

    /// How far into `turn`'s audio the device got before it was stopped.
    pub fn heard_through(&self, turn: u64) -> u64 {
        let s = self.state.lock().unwrap();
        if s.counted == turn {
            s.cut.unwrap_or(s.played)
        } else if s.before.0 == turn {
            s.before.1
        } else {
            0
        }
    }

    pub fn close(&self, turn: u64) {
        let mut s = self.state.lock().unwrap();
        if s.turn == turn {
            s.open = false;
        }
    }

    /// A barge-in: drop everything queued except uninterruptible audio, and refuse further audio from the current turn.
    pub fn flush(&self) {
        self.flush_with(false);
    }

    /// An explicit "stop": nothing at all keeps playing.
    pub fn flush_all(&self) {
        self.flush_with(true);
    }

    fn flush_with(&self, everything: bool) {
        self.duck(false);
        let mut s = self.state.lock().unwrap();
        let played = s.played;
        s.cut.get_or_insert(played);
        if everything {
            self.stops.fetch_add(1, Ordering::SeqCst);
            s.queue.clear();
            s.runs.clear();
        } else {
            s.drop_interruptible();
        }
        s.turn = 0;
        s.open = false;
        s.flush_requested = Some(Instant::now());
        s.silent_at = None;
        self.space.notify_all();
    }

    pub fn is_drained(&self) -> bool {
        let s = self.state.lock().unwrap();
        s.queue.is_empty() && !s.open
    }

    /// When `turn` first became audible. Scoped, so an earlier turn's value is never mistaken for this one's.
    pub fn first_audible(&self, turn: u64) -> Option<Instant> {
        self.state.lock().unwrap().first_audible.filter(|(t, _)| *t == turn).map(|(_, at)| at)
    }

    /// Time from the last flush until the device was due to play silence.
    pub fn flush_latency(&self) -> Option<Duration> {
        let s = self.state.lock().unwrap();
        Some(s.silent_at?.saturating_duration_since(s.flush_requested?))
    }

    /// Fill one callback's worth of mono audio. `delay` is callback-to-speaker time reported by the device.
    pub fn pull(&self, out: &mut [f32], delay: Duration, stats: &DeviceStats) {
        out.fill(0.0);
        self.level.store(0, Ordering::Relaxed);
        let now = Instant::now();
        let mut s = self.state.lock().unwrap();
        if s.flush_requested.is_some() && s.silent_at.is_none() {
            s.silent_at = Some(now + delay);
        }
        if !s.started && (s.queue.len() >= self.prebuffer || (!s.open && !s.queue.is_empty())) {
            s.started = true;
        }
        if !s.started {
            return;
        }
        let n = out.len().min(s.queue.len());
        s.played += n as u64;
        let level = if self.ducked.load(std::sync::atomic::Ordering::Relaxed) { 0.25 } else { 1.0 };
        for (i, v) in s.queue.drain(..n).enumerate() {
            out[i] = v * level;
        }
        s.consumed(n);
        let rms = (out.iter().map(|v| v * v).sum::<f32>() / out.len().max(1) as f32).sqrt();
        self.level.store(rms.to_bits(), Ordering::Relaxed);
        if s.first_audible.is_none() && s.turn != 0 {
            if let Some(i) = out[..n].iter().position(|v| v.abs() > 0.004) {
                s.first_audible = Some((s.turn, now + delay + Duration::from_secs_f64(i as f64 / self.rate as f64)));
            }
        }
        if n < out.len() && s.open {
            if !s.starving {
                stats.starvations.fetch_add(1, Ordering::Relaxed);
                s.starving = true;
            }
            stats.starved_samples.fetch_add((out.len() - n) as u64, Ordering::Relaxed);
        } else {
            s.starving = false;
        }
        self.space.notify_all();
    }
}

fn pick(input: bool, name: Option<&str>) -> anyhow::Result<cpal::Device> {
    let host = cpal::default_host();
    let found = match name {
        Some(n) => host.devices()?.find(|d| d.id().map(|i| i.to_string().contains(n)).unwrap_or(false)),
        None if input => host.default_input_device(),
        None => host.default_output_device(),
    };
    found.ok_or_else(|| anyhow::anyhow!("no {} device", if input { "input" } else { "output" }))
}

pub fn list_devices() -> anyhow::Result<()> {
    for d in cpal::default_host().devices()? {
        let (i, o) = (d.default_input_config().ok(), d.default_output_config().ok());
        println!("{}  in={} out={}", d.id()?, i.map(|c| format!("{}Hz/{}ch", c.sample_rate(), c.channels())).unwrap_or("-".into()),
                 o.map(|c| format!("{}Hz/{}ch", c.sample_rate(), c.channels())).unwrap_or("-".into()));
    }
    Ok(())
}

/// Which channel of a capture device to listen to: the strongest, changed only when another is clearly stronger. Averaging them
/// cancels a voice that arrives in opposite phase and dilutes one that reaches only one channel.
struct ChannelPick {
    energy: Vec<f32>,
    fresh: Vec<f32>,
    current: usize,
}

impl ChannelPick {
    fn new(channels: usize) -> Self {
        ChannelPick { energy: vec![0.0; channels], fresh: vec![0.0; channels], current: 0 }
    }

    fn choose<F: Iterator<Item = f32>>(&mut self, frames: impl Iterator<Item = F>) -> usize {
        self.fresh.iter_mut().for_each(|e| *e = 0.0);
        let mut n = 0u32;
        for frame in frames {
            n += 1;
            for (e, x) in self.fresh.iter_mut().zip(frame) {
                *e += x * x;
            }
        }
        for (held, e) in self.energy.iter_mut().zip(&self.fresh) {
            *held = 0.9 * *held + 0.1 * e / n.max(1) as f32;
        }
        let best = (0..self.energy.len()).max_by(|a, b| self.energy[*a].total_cmp(&self.energy[*b])).unwrap_or(0);
        if self.energy[best] > 2.0 * self.energy[self.current] {
            self.current = best;
        }
        self.current
    }
}

fn input_stream<T>(dev: &cpal::Device, cfg: cpal::StreamConfig, tx: Sender<Chunk>, stats: Arc<DeviceStats>) -> anyhow::Result<cpal::Stream>
where
    T: SizedSample,
    f32: FromSample<T>,
{
    let ch = cfg.channels as usize;
    let mut pick = ChannelPick::new(ch);
    let st = stats.clone();
    Ok(dev.build_input_stream(
        cfg,
        move |data: &[T], info: &cpal::InputCallbackInfo| {
            let ts = info.timestamp();
            let age = ts.callback.saturating_duration_since(ts.capture);
            st.input_latency_us.store(age.as_micros() as u64, Ordering::Relaxed);
            let listen_to = pick.choose(data.chunks_exact(ch).map(|f| f.iter().map(|&s| f32::from_sample(s))));
            let samples = data.chunks_exact(ch).map(|f| f32::from_sample(f[listen_to])).collect();
            let now = Instant::now();
            if tx.try_send(Chunk { samples, captured: now.checked_sub(age).unwrap_or(now) }).is_err() {
                st.capture_dropped.fetch_add(1, Ordering::Relaxed);
            }
        },
        move |e| count_error(&e, &stats, true),
        None,
    )?)
}

fn count_error(e: &cpal::Error, stats: &DeviceStats, input: bool) {
    match e.kind() {
        cpal::ErrorKind::Xrun => {
            let c = if input { &stats.capture_xruns } else { &stats.playback_xruns };
            c.fetch_add(1, Ordering::Relaxed);
        }
        cpal::ErrorKind::RealtimeDenied => {}
        _ => {
            // A stream whose sound server has gone reports the same failure as fast as it can be called (millions of times
            // a minute); the first few are enough. `FAILED_STREAM` is when the caller gives the stream up for dead.
            if stats.stream_errors.fetch_add(1, Ordering::Relaxed) < 3 {
                eprintln!("audio stream error: {e}");
            }
        }
    }
}

/// Start capture. The returned stream must be kept alive.
pub fn capture(name: Option<&str>, stats: Arc<DeviceStats>) -> anyhow::Result<(cpal::Stream, Receiver<Chunk>, u32)> {
    let dev = pick(true, name)?;
    let sup = dev.default_input_config()?;
    let rate = sup.sample_rate();
    let cfg: cpal::StreamConfig = sup.config();
    let (tx, rx) = bounded(256);
    let stream = match sup.sample_format() {
        SampleFormat::F32 => input_stream::<f32>(&dev, cfg, tx, stats)?,
        SampleFormat::I16 => input_stream::<i16>(&dev, cfg, tx, stats)?,
        SampleFormat::I32 => input_stream::<i32>(&dev, cfg, tx, stats)?,
        f => anyhow::bail!("unsupported capture format {f}"),
    };
    stream.play()?;
    Ok((stream, rx, rate))
}

fn output_stream<T>(dev: &cpal::Device, cfg: cpal::StreamConfig, player: Arc<Player>, gain: f32,
                    reference: Sender<Vec<f32>>, stats: Arc<DeviceStats>) -> anyhow::Result<cpal::Stream>
where
    T: SizedSample + FromSample<f32>,
{
    let ch = cfg.channels as usize;
    let st = stats.clone();
    let mut mono: Vec<f32> = Vec::new();
    Ok(dev.build_output_stream(
        cfg,
        move |out: &mut [T], info: &cpal::OutputCallbackInfo| {
            let ts = info.timestamp();
            let delay = ts.playback.saturating_duration_since(ts.callback);
            st.output_latency_us.store(delay.as_micros() as u64, Ordering::Relaxed);
            mono.resize(out.len() / ch, 0.0);
            player.pull(&mut mono, delay, &st);
            for (frame, v) in out.chunks_exact_mut(ch).zip(&mono) {
                frame.fill(T::from_sample(v * gain));
            }
            // What the loudspeaker actually receives is the echo reference; dropping when full is harmless.
            let _ = reference.try_send(mono.iter().map(|v| v * gain).collect());
        },
        move |e| count_error(&e, &stats, false),
        None,
    )?)
}

/// Start playback. Returns the stream, the queue to feed, and the echo reference.
pub fn playback(name: Option<&str>, gain: f32, stats: Arc<DeviceStats>) -> anyhow::Result<(cpal::Stream, Arc<Player>, Receiver<Vec<f32>>)> {
    let dev = pick(false, name)?;
    let sup = dev.default_output_config()?;
    let rate = sup.sample_rate();
    let cfg: cpal::StreamConfig = sup.config();
    let player = Arc::new(Player::new(rate));
    let (tx, rx) = bounded(256);
    let p = player.clone();
    let stream = match sup.sample_format() {
        SampleFormat::F32 => output_stream::<f32>(&dev, cfg, p, gain, tx, stats)?,
        SampleFormat::I16 => output_stream::<i16>(&dev, cfg, p, gain, tx, stats)?,
        SampleFormat::I32 => output_stream::<i32>(&dev, cfg, p, gain, tx, stats)?,
        f => anyhow::bail!("unsupported playback format {f}"),
    };
    stream.play()?;
    Ok((stream, player, rx))
}

/// A room that exists only as numbers, for exercising the real listening loop from a recording. The microphone delivers
/// `speech` (16 kHz) in real time; what the assistant "plays" is pulled from the queue at the same pace, handed to the echo
/// canceller as its reference and mixed back into the microphone, delayed and scaled. No audio device is opened. This is a
/// linear, fixed-delay echo: it says nothing about a real loudspeaker in a real room.
#[allow(clippy::too_many_arguments)]
pub fn virtual_room(speech: Vec<f32>, player: Arc<Player>, reference: Sender<Vec<f32>>, mic: Sender<Chunk>, stats: Arc<DeviceStats>,
                    echo_gain: f32, delay_ms: u32, tail: Duration) {
    let mut line: std::collections::VecDeque<f32> = std::iter::repeat(0.0).take(16 * delay_ms as usize).collect();
    let start = Instant::now();
    let total = speech.len() + (tail.as_secs_f64() * 16000.0) as usize;
    let mut out = vec![0.0f32; 480]; // 10 ms at 48 kHz
    for (tick, at) in (0..total).step_by(160).enumerate() {
        let due = start + Duration::from_millis(10 * (tick as u64 + 1));
        std::thread::sleep(due.saturating_duration_since(Instant::now()));
        player.pull(&mut out, Duration::ZERO, &stats);
        let _ = reference.try_send(out.clone());
        line.extend(out.chunks_exact(3).map(|c| (c[0] + c[1] + c[2]) / 3.0));
        let samples = (at..at + 160)
            .map(|i| (speech.get(i).copied().unwrap_or(0.0) + echo_gain * line.pop_front().unwrap_or(0.0)).clamp(-1.0, 1.0))
            .collect();
        if mic.send(Chunk { samples, captured: Instant::now() }).is_err() {
            return;
        }
    }
}

/// Brings a device-rate stream to 16 kHz.
pub struct To16k(Resampler);
impl To16k {
    pub fn new(rate: u32) -> Self {
        To16k(Resampler::new(rate, 16000))
    }
    pub fn push(&mut self, x: &[f32], out: &mut Vec<f32>) {
        self.0.push(x, out)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_late_producer_from_an_older_turn_cannot_add_audio_to_a_newer_one() {
        let p = Player::new(8000);
        p.begin(1);
        assert!(p.push(1, &[0.1; 100]));
        p.begin(2);
        assert_eq!(p.queued(), 0, "starting a turn drops the previous turn's queue");
        assert!(!p.push(1, &[0.9; 100]), "synthesis that finishes late for turn 1 is discarded");
        assert_eq!(p.queued(), 0);
        assert!(p.push(2, &[0.2; 100]));
        p.close(1);
        assert!(!p.is_drained(), "an old turn closing must not close the current one");
    }

    #[test]
    fn the_queue_is_bounded_and_a_blocked_producer_is_released_by_a_flush() {
        let p = Arc::new(Player::new(1000));          // 30 s cap = 30000 samples
        p.begin(7);
        assert!(p.push(7, &vec![0.1; 29_000]));
        let q = p.clone();
        let t = std::thread::spawn(move || q.push(7, &vec![0.1; 5_000]));      // would exceed the cap: blocks
        std::thread::sleep(Duration::from_millis(150));
        assert!(p.queued() <= 30_000, "queue exceeded its bound: {}", p.queued());
        let t0 = Instant::now();
        p.flush();                                    // an interruption
        assert!(!t.join().unwrap(), "the blocked producer learns its audio was dropped");
        assert!(t0.elapsed() < Duration::from_millis(300));
        assert_eq!(p.queued(), 0);
        assert!(!p.push(7, &[0.1; 10]), "a flushed turn cannot resume playback");
    }

    #[test]
    fn flush_drops_audio_and_rejects_the_old_turn() {
        let p = Player::new(8000);
        let stats = DeviceStats::default();
        p.begin(1);
        assert!(p.push(1, &[0.5; 2000]));
        let mut out = [0.0; 160];
        p.pull(&mut out, Duration::from_millis(10), &stats);
        assert!(out[0] > 0.0 && p.first_audible(1).is_some());
        assert!(p.first_audible(2).is_none(), "another turn must not inherit it");
        p.flush();
        assert!(!p.push(1, &[0.5; 100]), "late audio from the cancelled turn");
        p.pull(&mut out, Duration::from_millis(10), &stats);
        assert!(out.iter().all(|&v| v == 0.0));
        assert!(p.flush_latency().unwrap() >= Duration::from_millis(10));
        p.begin(2);
        assert!(!p.push(1, &[0.5; 100]));
        assert!(p.push(2, &[0.5; 100]));
    }

    #[test]
    fn a_dry_queue_mid_reply_is_counted_once_per_gap() {
        let p = Player::new(8000);
        let stats = DeviceStats::default();
        p.begin(1);
        p.push(1, &[0.5; 900]);
        let mut out = [0.0; 1000];
        p.pull(&mut out, Duration::ZERO, &stats);
        p.pull(&mut out, Duration::ZERO, &stats);
        assert_eq!(stats.starvations.load(Ordering::Relaxed), 1);
        assert_eq!(stats.starved_samples.load(Ordering::Relaxed), 1100);
        p.close(1);
        assert!(p.is_drained());
    }

    #[test]
    fn an_approval_prompt_survives_a_barge_in_but_not_an_explicit_stop() {
        let p = Player::new(1000);
        let stats = DeviceStats::default();
        p.begin(1);
        assert!(p.push(1, &[0.3; 400]));
        p.push_protected(&[0.7; 300], p.stops());
        assert!(p.push(1, &[0.3; 200]));
        assert_eq!(p.queued(), 900);
        p.flush(); // the person talks over the reply
        assert_eq!((p.queued(), p.protected_queued()), (300, 300), "only the prompt stays");
        assert!(!p.push(1, &[0.3; 10]), "the interrupted turn still cannot add audio");
        p.begin(2); // the next request starts: the prompt is still not lost
        assert_eq!(p.protected_queued(), 300);
        assert!(p.push(2, &[0.2; 100]));
        let mut out = [0.0; 300];
        p.pull(&mut out, Duration::ZERO, &stats);
        assert!(out.iter().all(|&v| (v - 0.7).abs() < 1e-6), "the prompt plays first and whole");
        assert_eq!((p.queued(), p.protected_queued()), (100, 0));
        p.push_protected(&[0.7; 50], p.stops());
        p.flush_all(); // "stop" silences everything
        assert_eq!((p.queued(), p.protected_queued()), (0, 0));
    }

    #[test]
    fn a_partly_played_prompt_keeps_the_rest_through_a_flush() {
        let p = Player::new(1000);
        let stats = DeviceStats::default();
        p.begin(1);
        p.push_protected(&[0.7; 300], p.stops());
        let mut out = [0.0; 100];
        p.pull(&mut out, Duration::ZERO, &stats);
        p.flush();
        assert_eq!(p.protected_queued(), 200);
    }
}

#[cfg(test)]
mod channel_tests {
    #[test]
    fn the_channel_with_the_voice_is_listened_to() {
        let mut pick = super::ChannelPick::new(2);
        let mut feed = |a: f32, b: f32| pick.choose((0..160).map(|_| [a, b].into_iter()));
        assert_eq!(feed(0.001, 0.5), 1, "speech on the second channel only");
        assert_eq!(feed(0.5, 0.5), 1, "no change between equals");
        assert_eq!(feed(0.3, -0.3), 1, "opposite phase does not cancel: one channel is taken");
        for _ in 0..40 {
            feed(0.8, 0.01);
        }
        assert_eq!(feed(0.8, 0.01), 0);
    }
}
