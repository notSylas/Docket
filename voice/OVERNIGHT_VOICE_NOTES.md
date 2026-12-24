# Overnight voice notes (Stage 6A)

All verification below is on synthetic frame/event traces and unit tests. No microphone, speaker or device was opened,
no model was called. Real-microphone behaviour is UNVERIFIED.

## What already existed (not reimplemented)
- Stale-turn guard and cancel: runtime/src/session.rs (`Events::content` rejects output of an old or cancelled turn; `cancel_turn`; `Cancel` shuts sockets so pending reads unblock), plus the daemon/kernel cancel paths (runtime/src/kernel.rs, docket.rs) and harness.rs `cancel_test`.
- Barge-in onset: stricter `EndpointCfg::BARGE_IN` (vad.rs), sustained-speech overlap check with a second recogniser and own-voice comparison (main.rs overlap block), early "stop" (main.rs EARLY_STOP_*).
- Pre-roll 320 ms, 30 s max utterance (frontend.rs PREROLL/MAX_UTTERANCE); turn-model "go on" hold (main.rs hold_for); text-based `looks_unfinished` (pipeline.rs).
- Latency measurement against recordings (measure.rs), but no per-turn structured record with the stamps asked for.

## What changed
Rust (services/voice/runtime):
- New `src/turn_policy.rs`: `classify_ending` / `adaptive_end_frames` (shorter silence after a finished question, longer after fillers, trailing conjunctions/articles, commas; clamped 14..44 frames), `is_noise_burst` (<4 voiced frames), `PhaseMachine` (idle/listening/endpointing/thinking/speaking/interrupted, legal-transition table, trace with rejected moves), `TurnTiming::record` (speech_start, speech_end, endpoint_decided, asr_final, intent, first_token, tts_first_audio -> stage durations, null for missing/reversed stamps).
- `frontend.rs` Listener: counts voiced frames and drops an utterance with fewer than 4 (noise burst) on the end edge (not for push-to-talk; continued utterances are exempt).
- `main.rs`: while partials are on, the end-of-speech silence adapts to the provisional transcript each frame (wired). 
- NOT wired: `PhaseMachine` and `TurnTiming` are tested library code only; main.rs still keeps its own ad-hoc state. Wiring them into the live loop is the next step.

Python (services/voice/kivon):
- `tasks.py` `Task.emit`: after cancellation is requested, late delta/result/phase/succeeded events are dropped and counted (`dropped_after_cancel`), so a cancelled task can never show or speak a late reply.

## Tests
- Rust `cargo test --release --offline --locked` in services/voice/runtime: 54 passed, 0 failed (new: 8 turn_policy, 2 listener).
- Python `.venv-kivon/bin/python tools/run_tests.py`: 192 run, OK, 2 skipped (new: 4 in tests/test_turn_cancellation.py).

## Needs a human mic/speaker test
- Whether the adaptive silence feels right (22 frames ~700 ms base; complete question -> 13->14 frames ~450 ms; hesitation ~1.1 s) and that it does not cut people off; needs `--partials on` with real speech.
- 128 ms noise-burst floor against real clicks/coughs and very short words ("no", "stop").
- Barge-in over real playback with echo.
