//! The production turn path driven end to end with scripted engines and synthetic audio: no device, no model.
//! A reader thread stands in for the loudspeaker. What needs a human and real hardware is listed in
//! research/opensource-engineering/2026-12-23-1547/product/REPORT.md, not claimed here.
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use docket_proto::api::AskResult;
use serde_json::json;

use crate::audio::{DeviceStats, Player};
use crate::engines::{Answerer, Normalizer, Outcome, Progress, SttEngine, Transcript, TtsEngine};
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
    fn owns_conversation(&self) -> bool {
        true
    }
    fn answer(&self, history: &[(String, String)], q: &str, _c: &Cancel, on: &mut dyn FnMut(Progress)) -> anyhow::Result<Outcome> {
        let _ = history;
        self.asked.lock().unwrap().push(q.to_string());
        on(Progress::Phase(docket_proto::api::Phase::Retrieving));
        Ok(Outcome { meta: json!({}), verified: Some(Box::new(AskResult { answer: "The notice period is thirty days.".into(), ..Default::default() })),
                     approvals: self.approvals.clone() })
    }
}

fn core(brain: Brain) -> Option<Arc<Core>> {
    let root = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..");
    let norm = Normalizer::start(&root).expect("python3 and tools/norm_worker.py");
    Some(Arc::new(Core {
        root, events: Events::new(None, false).unwrap(), player: Arc::new(Player::new(16000)), stats: Arc::new(DeviceStats::default()),
        stt: Box::new(Stt("what is the notice period in the contract")), checker: None, tts: Box::new(Tts), brain: Box::new(brain), norm,
        history: Mutex::new(vec![]), confirm: Confirm::Never, awaiting: Mutex::new(None), unfinished: AtomicBool::new(false),
        confirm_rounds: Default::default(), sleep: AtomicBool::new(false), last_sources: Mutex::new(vec![]), proactivity: "off".into(),
        offer: Mutex::new(None), offered: Mutex::new(vec![]), last_result: Mutex::new(None), voiced: Default::default(),
        assistant: "Docket".into(), wake_names: vec![], spot_names: vec![], hearing: AtomicBool::new(false),
        named_interrupt: Default::default(), wait_playback: true, capture: None,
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
    for stage in ["asr", "intent", "llm_first_token", "tts_first_audio"] {
        assert!(record["stages_ms"][stage].is_number(), "{stage} missing: {record}");
    }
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
