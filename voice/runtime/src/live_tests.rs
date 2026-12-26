//! The production turn path driven end to end with scripted engines and synthetic audio: no device, no model.
//! A reader thread stands in for the loudspeaker. What needs a human and real hardware is listed in
//! research/opensource-engineering/2026-12-23-1547/product/REPORT.md, not claimed here.
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use docket_proto::api::AskResult;
use serde_json::json;

use crate::audio::{DeviceStats, Player};
use crate::engines::{Answerer, Outcome, Progress, SttEngine, Transcript, TtsEngine};
use crate::pipeline::{run_turn, Confirm, Core, Input};
use crate::session::{Cancel, Events};
use crate::turn_policy::Phase;

struct Stt(&'static str);
impl SttEngine for Stt {
    fn name(&self) -> String {
        "scripted".into()
    }
    fn transcribe(&self, _pcm: &[f32], _c: &Cancel) -> anyhow::Result<Transcript> {
        Ok(Transcript { text: self.0.into(), words: vec![] })
    }
}

/// 100 ms of a constant per word, so audio is countable and distinguishable by level.
struct Tts;
impl TtsEngine for Tts {
    fn name(&self) -> String {
        "scripted".into()
    }
    fn rate(&self) -> u32 {
        16000
    }
    fn synthesize(&self, text: &str, cancel: &Cancel, sink: &mut dyn FnMut(&[f32]) -> bool) -> anyhow::Result<()> {
        let level = if text.contains("approval") { 0.8 } else { 0.3 };
        for _ in text.split_whitespace() {
            if cancel.is_cancelled() || !sink(&vec![level; 1600]) {
                break;
            }
        }
        Ok(())
    }
}

struct Brain {
    approvals: Vec<String>,
    asked: Mutex<Vec<String>>,
}
impl Answerer for Brain {
    fn answer(&self, q: &str, _c: &Cancel, on: &mut dyn FnMut(Progress)) -> anyhow::Result<Outcome> {
        self.asked.lock().unwrap().push(q.to_string());
        on(Progress::Phase(docket_proto::api::Phase::Retrieving));
        Ok(Outcome { meta: json!({}), verified: Some(Box::new(AskResult { answer: "The notice period is thirty days.".into(), ..Default::default() })),
                     approvals: self.approvals.clone(), asks: false, said: String::new() })
    }
}

fn core(brain: Brain) -> Option<Arc<Core>> {
    let root = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..");
    Some(Arc::new(Core {
        root, events: Events::new(None, false).unwrap(), player: Arc::new(Player::new(16000)), stats: Arc::new(DeviceStats::default()),
        stt: Box::new(Stt("what is the notice period in the contract")), checker: None, tts: Box::new(Tts), brain: Box::new(brain),
        confirm: Confirm::Never, awaiting: Mutex::new(None), unfinished: AtomicBool::new(false),
        confirm_rounds: Default::default(), sleep: AtomicBool::new(false), last_sources: Mutex::new(vec![]),
        voiced: Default::default(),
        assistant: "Docket".into(), wake_names: vec![], spot_names: vec![], hearing: AtomicBool::new(false),
        named_interrupt: Default::default(), pressed: Default::default(), doubtful: Default::default(), deafen: Default::default(), cut_off: Default::default(), push_to_talk: Default::default(),
        clarifying: Default::default(), chiming: Default::default(), speak_replies: AtomicBool::new(true), wait_playback: true, capture: None,
    }))
}

/// The loudspeaker: pulls 10 ms blocks and records the levels it played.
fn speaker(player: Arc<Player>, stop: Arc<AtomicBool>) -> std::thread::JoinHandle<Vec<f32>> {
    std::thread::spawn(move || {
        let stats = DeviceStats::default();
        let mut played = vec![];
        let mut block = [0.0f32; 160];
        while !stop.load(Ordering::SeqCst) {
            player.pull(&mut block, Duration::ZERO, &stats);
            played.extend(block.iter().copied().filter(|v| *v != 0.0));
            std::thread::sleep(Duration::from_millis(10));
        }
        played
    })
}

#[test]
fn a_spoken_turn_walks_the_phases_stamps_every_stage_and_returns_to_listening() {
    let Some(core) = core(Brain { approvals: vec![], asked: Mutex::default() }) else { return };
    let ev = &core.events;
    ev.speech_started();
    ev.stamp_at(crate::session::Stage::SpeechEnd, Instant::now());
    ev.stamp(crate::session::Stage::EndpointDecided);
    let turn = ev.new_turn();
    ev.utterance_accepted();
    ev.begin_turn(turn.id);
    let stop = Arc::new(AtomicBool::new(false));
    let spk = speaker(core.player.clone(), stop.clone());
    let out = run_turn(&core, &turn, Input::Audio(vec![0.1; 16000], Instant::now()), false).unwrap();
    let record = ev.finish_turn(&turn).expect("a timing record");
    stop.store(true, Ordering::SeqCst);
    let played = spk.join().unwrap();
    assert!(!played.is_empty(), "the answer was spoken");
    assert_eq!(ev.phase(), Phase::Listening);
    assert_eq!(ev.rejected_transitions(), 0, "every step the production path takes is legal");
    for stage in ["asr", "intent", "tts_first_audio"] {
        assert!(record["stages_ms"][stage].is_number(), "{stage} missing: {record}");
    }
    // This answerer reports only a phase: that is not a first token.
    assert!(record["stages_ms"]["llm_first_token"].is_null(), "{record}");
    assert_eq!(out["interrupted"], json!(false));
}

#[test]
fn an_approval_prompt_is_heard_whole_after_the_person_talks_over_it_but_not_after_stop() {
    for explicit_stop in [false, true] {
        let brain = Brain { approvals: vec!["Task 3 is waiting for your approval.".into()], asked: Mutex::default() };
        let Some(core) = core(brain) else { return };
        let turn = core.events.new_turn();
        core.events.utterance_accepted();
        core.events.begin_turn(turn.id);
        let stop = Arc::new(AtomicBool::new(false));
        let spk = speaker(core.player.clone(), stop.clone());
        let c2 = core.clone();
        let t2 = turn.clone();
        let worker = std::thread::spawn(move || run_turn(&c2, &t2, Input::Audio(vec![0.1; 16000], Instant::now()), false));
        // Wait until the approval prompt is queued, then talk over it.
        let started = Instant::now();
        while core.player.protected_queued() == 0 && started.elapsed() < Duration::from_secs(10) {
            std::thread::sleep(Duration::from_millis(5));
        }
        assert!(core.player.protected_queued() > 0, "the approval prompt was queued as uninterruptible");
        core.events.cancel_turn(&turn);
        core.events.interrupted();
        if explicit_stop {
            core.player.flush_all();
        } else {
            core.player.flush();
        }
        worker.join().unwrap().unwrap();
        let remaining = core.player.protected_queued();
        if explicit_stop {
            assert_eq!(remaining, 0);
        }
        let waited = Instant::now();
        while core.player.queued() > 0 && waited.elapsed() < Duration::from_secs(5) {
            std::thread::sleep(Duration::from_millis(10));
        }
        stop.store(true, Ordering::SeqCst);
        let played = spk.join().unwrap();
        let prompt = played.iter().filter(|v| (**v - 0.8).abs() < 1e-3).count();
        // 6 words at 100 ms and 16 kHz output rate: the prompt is 9600 samples ("Task 3 is waiting for your approval." is 7 words).
        if explicit_stop {
            assert!(prompt < 11200, "stop cut the prompt: {prompt}");
        } else {
            assert_eq!(prompt, 11200, "the whole prompt was heard after a barge-in");
        }
        assert_eq!(core.events.phase(), Phase::Listening);
    }
}

/// The live control loop (`talk`) with recognisers and a turn model that are slow or never come back (audit A08). Frames and
/// commands go in through the same channels the microphone and the desktop use; what happened is read from the event log.
mod control_loop {
    use super::*;
    use crate::decide::TurnEnd;
    use crate::frontend::Frame;
    use crossbeam_channel::{unbounded, Sender};
    use std::sync::atomic::AtomicUsize;

    /// Returns its words after `delay`, taking no notice of being cancelled; notes whether it was.
    #[derive(Clone)]
    struct Slow {
        words: &'static str,
        delay: Duration,
        cancelled: Arc<AtomicUsize>,
        calls: Arc<AtomicUsize>,
    }
    impl Slow {
        fn new(words: &'static str, delay_ms: u64) -> Self {
            Slow { words, delay: Duration::from_millis(delay_ms), cancelled: Default::default(), calls: Default::default() }
        }
        fn wait(&self, cancel: &Cancel) {
            self.calls.fetch_add(1, Ordering::SeqCst);
            let until = Instant::now() + self.delay;
            let mut seen = false;
            while Instant::now() < until {
                if cancel.is_cancelled() && !seen {
                    seen = true;
                    self.cancelled.fetch_add(1, Ordering::SeqCst);
                }
                std::thread::sleep(Duration::from_millis(5));
            }
        }
    }
    impl SttEngine for Slow {
        fn name(&self) -> String {
            format!("slow {:p}", Arc::as_ptr(&self.calls))
        }
        fn transcribe(&self, _pcm: &[f32], c: &Cancel) -> anyhow::Result<Transcript> {
            self.wait(c);
            Ok(Transcript { text: self.words.into(), words: vec![] })
        }
    }
    impl TurnEnd for Slow {
        fn complete(&self, _pcm: &[f32], c: &Cancel) -> anyhow::Result<f64> {
            self.wait(c);
            Ok(0.9)
        }
    }

    struct Loop {
        frames: Sender<Frame>,
        cmds: Sender<String>,
        log: std::path::PathBuf,
        speaker_stop: Arc<AtomicBool>,
        core: Arc<Core>,
        thread: Option<std::thread::JoinHandle<()>>,
    }

    fn start(name: &str, stt: Slow, checker: Slow, turns: Option<Slow>) -> Option<Loop> {
        let log = std::env::temp_dir().join(format!("docket-voice-loop-{}-{name}.jsonl", std::process::id()));
        let mut core = Arc::try_unwrap(core(Brain { approvals: vec![], asked: Mutex::default() })?).ok()?;
        core.events = Events::new(log.to_str(), false).unwrap();
        core.stt = Box::new(stt);
        core.checker = Some(Box::new(checker));
        core.spot_names = vec!["kivon".into()];
        let core = Arc::new(core);
        let speaker_stop = Arc::new(AtomicBool::new(false));
        speaker(core.player.clone(), speaker_stop.clone());
        let ((frames, frames_rx), (cmds, cmds_rx)) = (unbounded(), unbounded());
        let c = core.clone();
        let thread = std::thread::spawn(move || {
            let opts = [("hands-free", ""), ("voice-stop", "on")].map(|(k, v)| (k.to_string(), v.to_string())).into_iter().collect();
            let args = crate::Args { cmd: "talk".into(), opts, rest: vec![] };
            let turns = turns.map(|t| Arc::new(t) as Arc<dyn TurnEnd>);
            crate::talk(&args, c, frames_rx, cmds_rx, &AtomicBool::new(false), turns).unwrap();
        });
        std::thread::sleep(Duration::from_millis(400)); // the loop is deaf for 300 ms after it starts
        Some(Loop { frames, cmds, log, speaker_stop, core, thread: Some(thread) })
    }

    impl Loop {
        fn audio(&self, frames: usize, voiced: bool) {
            for _ in 0..frames {
                let (level, prob) = if voiced { (0.2, 0.99) } else { (0.0, 0.0) };
                self.frames.send(Frame { pcm: vec![level; 512], prob, captured: Instant::now(), spot: vec![], spot2: vec![], echo_ok: true }).unwrap();
            }
        }
        fn utterance(&self) {
            self.audio(40, true);
            self.audio(30, false);
        }
        fn count(&self, needle: &str) -> usize {
            std::fs::read_to_string(&self.log).unwrap_or_default().lines().filter(|l| l.contains(needle)).count()
        }
        /// How long until the event shows in the log; panics after `limit_ms`.
        fn within(&self, limit_ms: u64, needle: &str) -> Duration {
            let from = Instant::now();
            while self.count(needle) == 0 {
                assert!(from.elapsed() < Duration::from_millis(limit_ms), "no {needle} within {limit_ms} ms: {}", std::fs::read_to_string(&self.log).unwrap_or_default());
                std::thread::sleep(Duration::from_millis(5));
            }
            from.elapsed()
        }
    }

    impl Drop for Loop {
        fn drop(&mut self) {
            let _ = self.cmds.send("q".into());
            if let Some(t) = self.thread.take() {
                let joined = t.join();
                if !std::thread::panicking() {
                    joined.expect("the control loop");
                }
            }
            self.speaker_stop.store(true, Ordering::SeqCst);
            let _ = std::fs::remove_file(&self.log);
        }
    }

    const ASK: &str = "What is the notice period in the contract?";
    const SENT: &str = "\"utterance_audio\"";

    fn wait_for(calls: &Arc<AtomicUsize>) {
        let from = Instant::now();
        while calls.load(Ordering::SeqCst) == 0 {
            assert!(from.elapsed() < Duration::from_secs(2), "the recogniser was never asked");
            std::thread::sleep(Duration::from_millis(5));
        }
    }

    #[test]
    fn a_press_that_hears_nothing_says_so_and_sends_nothing() {
        let Some(l) = start("nothing", Slow::new(ASK, 10), Slow::new(ASK, 10), None) else { return };
        for c in ["mode ptt", "ptt start"] {
            l.cmds.send(c.into()).unwrap();
        }
        std::thread::sleep(Duration::from_millis(100));
        l.audio(10, false);
        l.cmds.send("ptt end".into()).unwrap();
        l.within(1000, "\"no_speech\"");
        std::thread::sleep(Duration::from_millis(300));
        assert!(l.core.voiced.lock().unwrap().iter().any(|s| s.contains("only heard silence")));
        assert_eq!(l.count(SENT), 0);
    }

    #[test]
    fn a_held_press_is_not_sent_by_a_pause_only_by_letting_go() {
        let Some(l) = start("hold", Slow::new(ASK, 10), Slow::new(ASK, 10), None) else { return };
        for c in ["mode ptt", "ptt hold"] {
            l.cmds.send(c.into()).unwrap();
        }
        std::thread::sleep(Duration::from_millis(100));
        l.audio(40, true);
        l.audio(150, false); // nearly five seconds of thinking
        std::thread::sleep(Duration::from_millis(600));
        assert_eq!(l.count(SENT), 0, "sent while still held");
        l.cmds.send("ptt end".into()).unwrap();
        l.within(2000, SENT);
    }

    #[test]
    fn pressing_send_gets_quiet_speech_tried_like_waiting_does() {
        let Some(l) = start("quiet", Slow::new(ASK, 10), Slow::new(ASK, 10), None) else { return };
        for c in ["mode ptt", "ptt start"] {
            l.cmds.send(c.into()).unwrap();
        }
        std::thread::sleep(Duration::from_millis(100));
        for _ in 0..40 {
            l.frames.send(Frame { pcm: vec![0.02; 512], prob: 0.1, captured: Instant::now(), spot: vec![], spot2: vec![], echo_ok: true }).unwrap();
        }
        std::thread::sleep(Duration::from_millis(100));
        l.cmds.send("ptt end".into()).unwrap();
        l.within(2000, SENT);
    }

    #[test]
    fn a_request_cut_at_the_length_limit_says_so_in_every_mode() {
        let Some(l) = start("long", Slow::new(ASK, 10), Slow::new(ASK, 10), None) else { return };
        l.audio((16000usize * 30).div_ceil(512), true);
        l.audio(30, false);
        l.within(5000, "30 second limit");
    }

    #[test]
    fn a_reading_that_takes_too_long_is_said_not_dropped_silently() {
        let Some(l) = start("late", Slow::new(ASK, 12_000), Slow::new(ASK, 12_000), None) else { return };
        l.utterance();
        let from = Instant::now();
        while !l.core.voiced.lock().unwrap().iter().any(|s| s.contains("make that out")) {
            assert!(from.elapsed() < Duration::from_secs(11), "nothing was said");
            std::thread::sleep(Duration::from_millis(50));
        }
        assert_eq!(l.count(SENT), 0);
    }

    #[test]
    fn asking_it_to_stop_listening_turns_the_microphone_off_and_replies_can_be_silenced() {
        let ask = "Stop listening.";
        let Some(l) = start("deaf", Slow::new(ask, 10), Slow::new(ask, 10), None) else { return };
        l.cmds.send("speak off".into()).unwrap();
        l.within(500, "speak_replies");
        l.utterance();
        l.within(3000, "\"mode\":\"off\"");
        assert!(l.core.voiced.lock().unwrap().is_empty(), "something was read aloud");
    }

    #[test]
    fn a_recognised_utterance_is_sent_once() {
        let Some(l) = start("ok", Slow::new(ASK, 50), Slow::new(ASK, 50), Some(Slow::new("", 20))) else { return };
        l.utterance();
        l.within(3000, SENT);
        std::thread::sleep(Duration::from_millis(400));
        assert_eq!(l.count(SENT), 1);
    }

    #[test]
    fn the_cancel_key_and_mute_do_not_wait_for_a_hung_recogniser_and_its_late_reading_is_refused() {
        for (name, command, shows) in [("x", "x", "\"cancelled\""), ("m", "m", "\"microphone\""), ("off", "mode off", "\"mode\":\"off\"")] {
            let (stt, checker) = (Slow::new(ASK, 1500), Slow::new(ASK, 1500));
            let Some(l) = start(name, stt.clone(), checker.clone(), None) else { return };
            l.utterance();
            wait_for(&stt.calls);
            l.cmds.send(command.into()).unwrap();
            let took = l.within(300, shows);
            println!("{command} acted on in {} ms while recognition hung", took.as_millis());
            std::thread::sleep(Duration::from_millis(1800)); // the readings arrive now
            assert_eq!(l.count(SENT), 0, "{command}: a cancelled utterance was sent");
            assert_eq!(stt.cancelled.load(Ordering::SeqCst) + checker.cancelled.load(Ordering::SeqCst), 2, "{command}: requests not cancelled");
        }
    }

    #[test]
    fn push_to_talk_and_the_cancel_key_do_not_wait_for_a_hung_turn_model() {
        for (name, command) in [("turn-x", "x"), ("turn-ptt", "ptt start")] {
            let turns = Slow::new("", 1500);
            let Some(l) = start(name, Slow::new(ASK, 10), Slow::new(ASK, 10), Some(turns.clone())) else { return };
            l.utterance();
            wait_for(&turns.calls);
            l.cmds.send(command.into()).unwrap();
            l.within(300, if command == "x" { "\"cancelled\"" } else { "\"ptt\"" });
            std::thread::sleep(Duration::from_millis(1800));
            assert_eq!(l.count(SENT), 0, "{command}: a cancelled utterance was sent");
            assert_eq!(turns.cancelled.load(Ordering::SeqCst), 1);
        }
    }

    #[test]
    fn stop_said_over_a_reply_is_heard_while_the_endpoint_recogniser_hangs() {
        let primary = Slow::new(ASK, 20_000);
        let Some(l) = start("spot", primary.clone(), Slow::new("Stop.", 30), None) else { return };
        l.utterance();
        wait_for(&primary.calls);
        // A reply is being played (queued audio), with the endpoint decision still hung.
        assert!(l.core.player.push(0, &vec![0.3; 16000 * 3]));
        std::thread::sleep(Duration::from_millis(100));
        l.audio(20, true);
        l.within(500, "voice_interrupt");
        assert_eq!(l.count(SENT), 0);
    }

    #[test]
    fn a_spotter_that_hangs_does_not_delay_the_cancel_key() {
        let checker = Slow::new("Stop.", 1500);
        let Some(l) = start("spot-hung", Slow::new(ASK, 10), checker.clone(), None) else { return };
        assert!(l.core.player.push(0, &vec![0.3; 16000 * 3]));
        std::thread::sleep(Duration::from_millis(100));
        l.audio(20, true);
        wait_for(&checker.calls);
        l.cmds.send("x".into()).unwrap();
        l.within(300, "\"cancelled\"");
        std::thread::sleep(Duration::from_millis(1800));
        assert_eq!(l.count("voice_interrupt"), 0, "a late reading acted after the cancel");
    }

    #[test]
    fn more_speech_before_the_reading_is_back_stays_one_request() {
        let stt = Slow::new(ASK, 500);
        let Some(l) = start("merge", stt.clone(), Slow::new(ASK, 500), None) else { return };
        l.utterance();
        wait_for(&stt.calls);
        l.utterance();
        l.within(3000, SENT);
        std::thread::sleep(Duration::from_millis(800));
        assert_eq!(l.count(SENT), 1);
        assert!(stt.cancelled.load(Ordering::SeqCst) >= 1);
    }

    #[test]
    fn a_reading_that_never_comes_is_given_up_and_nothing_is_sent() {
        let (tx, rx) = unbounded();
        let mut jobs = crate::decide::Jobs::new(tx);
        let Some(core) = core(Brain { approvals: vec![], asked: Mutex::default() }) else { return };
        jobs.decide(&core, None, crate::decide::Utterance {
            before: vec![], piece: vec![0.1; 16000], t: Instant::now(), levels: Default::default(), awake: true, after_reply: false,
            over_reply: false, overlapped: false, answering: false, shown_open: false, waiting_reply: false, quiet_frames: 18,
            names: vec![], wake_mode: false,
        });
        assert!(!jobs.expired(Instant::now()));
        assert!(jobs.expired(Instant::now() + crate::decide::DECIDE_DEADLINE));
        let done = rx.recv_timeout(Duration::from_secs(2)).expect("the worker still answers");
        assert!(jobs.accept(done).is_none(), "late reading accepted");
    }
}

/// Calls "stop" (not talking over it) while the approval question is still being synthesized.
struct StopWhileSpeaking(Arc<Mutex<Option<Arc<Player>>>>);
impl TtsEngine for StopWhileSpeaking {
    fn name(&self) -> String {
        "scripted".into()
    }
    fn rate(&self) -> u32 {
        16000
    }
    fn synthesize(&self, text: &str, _c: &Cancel, sink: &mut dyn FnMut(&[f32]) -> bool) -> anyhow::Result<()> {
        // The prompt has its own level: the reply before it may already have been played when the stop lands.
        let prompt = text.contains("approval");
        if prompt {
            self.0.lock().unwrap().as_ref().unwrap().flush_all();
        }
        sink(&vec![if prompt { 0.8 } else { 0.3 }; 1600]);
        Ok(())
    }
}

#[test]
fn a_stop_during_synthesis_keeps_the_approval_prompt_from_being_queued() {
    let slot: Arc<Mutex<Option<Arc<Player>>>> = Default::default();
    let Some(mut core) = core(Brain { approvals: vec!["Task 3 is waiting for your approval.".into()], asked: Mutex::default() }) else { return };
    Arc::get_mut(&mut core).unwrap().tts = Box::new(StopWhileSpeaking(slot.clone()));
    *slot.lock().unwrap() = Some(core.player.clone());
    let turn = core.events.new_turn();
    core.events.begin_turn(turn.id);
    let stop = Arc::new(AtomicBool::new(false));
    let spk = speaker(core.player.clone(), stop.clone());
    run_turn(&core, &turn, Input::Text("run the report".into()), false).unwrap();
    std::thread::sleep(Duration::from_millis(100));
    stop.store(true, Ordering::SeqCst);
    let played = spk.join().unwrap();
    assert!(played.iter().all(|v| (*v - 0.8).abs() > 0.01), "the stopped prompt was spoken");
    assert_eq!(core.player.protected_queued(), 0);
}

/// Streams `drafted` while "writing", then publishes `answer`.
struct Drafting {
    drafted: &'static str,
    answer: &'static str,
}
impl Answerer for Drafting {
    fn answer(&self, _q: &str, _c: &Cancel, on: &mut dyn FnMut(Progress)) -> anyhow::Result<Outcome> {
        on(Progress::Token(self.drafted));
        Ok(Outcome { verified: Some(Box::new(AskResult { answer: self.answer.into(), ..Default::default() })), said: self.drafted.into(), ..Default::default() })
    }
}

fn spoken_for(core: &Arc<Core>, input: Input) -> Vec<String> {
    let turn = core.events.new_turn();
    core.events.begin_turn(turn.id);
    let stop = Arc::new(AtomicBool::new(false));
    let spk = speaker(core.player.clone(), stop.clone());
    let out = run_turn(core, &turn, input, false).unwrap();
    stop.store(true, Ordering::SeqCst);
    spk.join().unwrap();
    out["spoken"].as_array().into_iter().flatten().filter_map(|s| s.as_str().map(String::from)).collect()
}

#[test]
fn a_drafted_reply_is_spoken_once_and_a_withdrawn_one_is_corrected() {
    for (answer, expected) in [("Rain is likely. Take a coat.", vec!["Rain is likely.", "Take a coat."]),
                               ("Rain is likely.", vec!["Rain is likely."]),
                               ("I don't have a forecast.", vec!["Rain is likely.", "Let me correct that.", "I don't have a forecast."])] {
        let Some(mut core) = core(Brain { approvals: vec![], asked: Mutex::default() }) else { return };
        Arc::get_mut(&mut core).unwrap().brain = Box::new(Drafting { drafted: "Rain is likely.", answer });
        assert_eq!(spoken_for(&core, Input::Text("will it rain".into())), expected);
    }
}

struct Broken;
impl SttEngine for Broken {
    fn name(&self) -> String {
        "broken".into()
    }
    fn transcribe(&self, _pcm: &[f32], _c: &Cancel) -> anyhow::Result<Transcript> {
        anyhow::bail!("helper gone")
    }
}

#[test]
fn a_working_second_recogniser_is_asked_about_and_a_stale_question_is_dropped() {
    let Some(mut core) = core(Brain { approvals: vec![], asked: Mutex::default() }) else { return };
    {
        let c = Arc::get_mut(&mut core).unwrap();
        (c.stt, c.checker, c.confirm) = (Box::new(Broken), Some(Box::new(Stt("what is the notice period")) as Box<dyn SttEngine>), Confirm::Risky);
    }
    spoken_for(&core, Input::Audio(vec![0.1; 16000 * 3], Instant::now()));
    let mut waiting = core.awaiting.lock().unwrap().take().expect("the surviving reading is confirmed, not sent");
    assert_eq!(waiting.proposed, "what is the notice period");
    assert!(waiting.current(&core));
    waiting.context = "other documents".into();
    assert!(!waiting.current(&core));
}

/// Turns spoken replies off while the first piece is being synthesized, and notes whether it was told to carry on.
struct Silenced(Arc<Mutex<Option<Arc<Core>>>>, Arc<Mutex<Vec<bool>>>);
impl TtsEngine for Silenced {
    fn name(&self) -> String {
        "scripted".into()
    }
    fn rate(&self) -> u32 {
        16000
    }
    fn synthesize(&self, _t: &str, _c: &Cancel, sink: &mut dyn FnMut(&[f32]) -> bool) -> anyhow::Result<()> {
        if let Some(core) = self.0.lock().unwrap().as_ref() {
            core.speak_replies.store(false, Ordering::SeqCst);
        }
        self.1.lock().unwrap().push(sink(&[0.5; 1600]));
        Ok(())
    }
}

#[test]
fn turning_spoken_replies_off_stops_the_synthesis_in_progress() {
    let (slot, told): (Arc<Mutex<Option<Arc<Core>>>>, Arc<Mutex<Vec<bool>>>) = Default::default();
    let Some(mut core) = core(Brain { approvals: vec![], asked: Mutex::default() }) else { return };
    Arc::get_mut(&mut core).unwrap().tts = Box::new(Silenced(slot.clone(), told.clone()));
    *slot.lock().unwrap() = Some(core.clone());
    let turn = core.events.new_turn();
    core.events.begin_turn(turn.id);
    let stop = Arc::new(AtomicBool::new(false));
    let spk = speaker(core.player.clone(), stop.clone());
    crate::pipeline::say_now(&core, &turn, "A long reply.").unwrap();
    stop.store(true, Ordering::SeqCst);
    spk.join().unwrap();
    slot.lock().unwrap().take();
    assert_eq!(*told.lock().unwrap(), [false]);
    assert_eq!(core.player.queued(), 0);
}

/// Notes what it was told the recogniser delivered, request by request.
struct Heard(Arc<Mutex<Vec<bool>>>);
impl Answerer for Heard {
    fn heard(&self, heard: Option<serde_json::Value>) {
        self.0.lock().unwrap().push(heard.is_some());
    }
    fn answer(&self, _q: &str, _c: &Cancel, _on: &mut dyn FnMut(Progress)) -> anyhow::Result<Outcome> {
        Ok(Outcome::default())
    }
}

#[test]
fn what_was_heard_is_attached_only_to_the_request_it_belongs_to() {
    let told: Arc<Mutex<Vec<bool>>> = Default::default();
    let Some(mut core) = core(Brain { approvals: vec![], asked: Mutex::default() }) else { return };
    Arc::get_mut(&mut core).unwrap().brain = Box::new(Heard(told.clone()));
    let stop = Arc::new(AtomicBool::new(false));
    let spk = speaker(core.player.clone(), stop.clone());
    for input in [Input::Audio(vec![0.1; 16000], Instant::now()), Input::Text("and last year?".into())] {
        let turn = core.events.new_turn();
        core.events.begin_turn(turn.id);
        run_turn(&core, &turn, input, false).unwrap();
    }
    stop.store(true, Ordering::SeqCst);
    spk.join().unwrap();
    assert_eq!(*told.lock().unwrap(), [true, false]);
}

/// A long reply, and a note of what it was told had been heard of it.
struct Long(Arc<Mutex<Vec<(String, bool)>>>);
const LONG: &str = "The first delivery arrives early in the morning. The second delivery arrives after lunch. The third delivery arrives in the evening.";
impl Answerer for Long {
    fn spoke(&self, words: &str, completed: bool) {
        self.0.lock().unwrap().push((words.to_string(), completed));
    }
    fn answer(&self, _q: &str, _c: &Cancel, _on: &mut dyn FnMut(Progress)) -> anyhow::Result<Outcome> {
        Ok(Outcome { verified: Some(Box::new(AskResult { answer: LONG.into(), ..Default::default() })), ..Default::default() })
    }
}

#[test]
fn what_reached_the_loudspeaker_is_reported_whole_or_up_to_where_it_was_cut_off() {
    for cut in [false, true] {
        let told: Arc<Mutex<Vec<(String, bool)>>> = Default::default();
        let Some(mut core) = core(Brain { approvals: vec![], asked: Mutex::default() }) else { return };
        Arc::get_mut(&mut core).unwrap().brain = Box::new(Long(told.clone()));
        let turn = core.events.new_turn();
        core.events.utterance_accepted();
        core.events.begin_turn(turn.id);
        let stop = Arc::new(AtomicBool::new(false));
        let spk = speaker(core.player.clone(), stop.clone());
        let (c2, t2) = (core.clone(), turn.clone());
        let worker = std::thread::spawn(move || run_turn(&c2, &t2, Input::Text("when are deliveries".into()), false));
        if cut {
            let started = Instant::now();
            while core.player.heard_through(turn.id) < 16000 && started.elapsed() < Duration::from_secs(10) {
                std::thread::sleep(Duration::from_millis(5));
            }
            core.events.cancel_turn(&turn);
            core.events.interrupted();
            core.player.flush();
        }
        worker.join().unwrap().unwrap();
        stop.store(true, Ordering::SeqCst);
        spk.join().unwrap();
        let told = told.lock().unwrap().clone();
        let [(words, completed)] = told.as_slice() else { panic!("one report: {told:?}") };
        assert_eq!(*completed, !cut, "{words}");
        if cut {
            assert!(words.starts_with("The first delivery") && !words.contains("evening"), "{words}");
        } else {
            assert!(words.ends_with("in the evening."), "{words}");
        }
    }
}

/// A second recogniser, another model, that hears nothing.
struct Silent;
impl SttEngine for Silent {
    fn name(&self) -> String {
        "another".into()
    }
    fn transcribe(&self, _p: &[f32], _c: &Cancel) -> anyhow::Result<Transcript> {
        Ok(Transcript::default())
    }
}

#[test]
fn words_the_second_recogniser_did_not_hear_at_all_are_asked_about() {
    let Some(mut core) = core(Brain { approvals: vec![], asked: Mutex::default() }) else { return };
    {
        let c = Arc::get_mut(&mut core).unwrap();
        c.checker = Some(Box::new(Silent));
        c.confirm = Confirm::Risky;
    }
    let turn = core.events.new_turn();
    core.events.begin_turn(turn.id);
    let stop = Arc::new(AtomicBool::new(false));
    let spk = speaker(core.player.clone(), stop.clone());
    run_turn(&core, &turn, Input::Audio(vec![0.1; 16000], Instant::now()), false).unwrap();
    stop.store(true, Ordering::SeqCst);
    spk.join().unwrap();
    assert!(core.awaiting.lock().unwrap().is_some(), "sent without asking");
}
