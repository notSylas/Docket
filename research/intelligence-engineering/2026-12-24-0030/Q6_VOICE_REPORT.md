# Q6 voice pipeline report (2026-12-24)

Scope: verify and complete the production voice path (local ASR, turn detection, kernel dispatch, synthesis, barge-in, continuity) using synthetic speech only. Zero Ollama/Qwen generations (ledger still 709 lines). Everything here is AUTOMATED and SIMULATED. Nothing is human-verified; physical microphone and speaker acceptance is PENDING (see Q6_HUMAN_ACCEPTANCE_CHECKLIST.md).

## State found
The pipeline already existed in `services/voice/runtime` (Rust `docket-voice-rd`): Silero VAD, adaptive end-of-speech policy (`turn_policy.rs`), local recognisers (whisper.cpp, Parakeet, streaming), Smart Turn hold model, wake phrase, TTS servers (Supertonic/Kokoro/Pocket), WebRTC/simulated echo cancellation, and `kernel.rs`, a client of `POST /v1/kernel/turns` and `/v1/kernel/cancel`. Q6 work was therefore verification against the product worktree, not new construction.

## What was verified (commands in the checklist file's appendix and below)
1. Rust runtime unit tests: `cargo test --release` in `services/voice/runtime`: 61 passed, 0 failed. Python voice tests (`tools/run_tests.py`, 196 tests): OK.
2. Recorded-audio barge-in, simulated room (synthetic Kokoro speech into the real capture front end, echo canceller, recognisers, cancellation, playback queue; stub kernel; `tools/interrupt_eval.py`, 6 cases x echo gain 0 and 0.3; `q6/interrupt_eval_summary.json`):
   - control (no interruption): 0 false interrupts in both gains, one turn sent.
   - "Stop." over a spoken reply: detected, stopped 58 ms (gain 0) and 28 ms (gain 0.3) after the word ended; old speech not resumed.
   - "Stop." while the kernel is still thinking: kernel cancel sent (1), detected ~255 ms after word end, no speech began.
   - "Hey Kivon, what is the deposit?" over a reply: interrupted by the name, the new question dispatched as a second turn.
   - "Kivon, stop.": detected by name (stop at -564 ms / -89 ms relative to the end of the words, i.e. while still speaking), no resume.
   - plain question without name over a reply: ignored (open floor), 0 false interrupts, as designed.
   Caveat: this is a simulated room; it says nothing about a person in a real room.
3. Kernel dispatch end to end with a deterministic model (`tools/kernel_voice_e2e.py`; `q6/kernel_voice_e2e.json`, PASS): synthetic speech of three "Hey Kivon ..." requests goes through the real runtime to a REAL `docketd` (built into the private target dir) with the fixture worker and a scripted loopback model server that stands in for Ollama (no Qwen contacted):
   - "what documents do I have?" answered deterministically (0 model calls), spoken at ~4.2-4.6 s after the request began (includes speech length and TTS start).
   - "what is 0.1 plus 0.2?" deterministic, 0 model calls.
   - "why is pottery glazed?" one scripted model call.
   - Exactly one conversation record; the three turns carry channel `voice`; a subsequent typed turn on channel `webview` continued the same conversation (conversation continuity across channels). 3 spoken replies observed in the runtime event log. ASR heard the wake name as "Kivan"; the wake logic and intent matching tolerated it.
4. Smart Turn adaptation investigated (`tools/turn_probe.py`, `q6/turn_probe.json`): the 8.7 MB v3.2 ONNX is already on disk and already used, hold-only (it can lengthen a wait, never cut anyone off). On 20 synthetic sentences with 500 ms of silence, no threshold both accepts whole sentences and detects truncations: at 0.5, 20/20 whole judged complete but only 1-4 of 20 cuts judged unfinished; at 0.95, 19/20 whole complete and 6/20 (45% cut, resynthesised) to 14/20 (65% abrupt cut) detected. This confirms the earlier 15/100 finding. DECISION: no adaptation justified; keep the hold-only role and the text/silence policy in `turn_policy.rs`. Real-voice pauses are untested.

## Changes made (additive)
- `services/voice/tools/interrupt_eval.py`, `aec_sim_eval.sh`: the binary path and TTS engine/voice can be overridden (`VOICE_RD_BIN`, `VOICE_TTS`, `VOICE_NAME`) so a private cargo target dir can be used.
- New `services/voice/tools/kernel_voice_e2e.py` and `tools/turn_probe.py`.
- Environment (untracked, gitignored): `services/voice/{build,models,.venv*}` are symlinks into the canonical Docket checkout, which holds model weights; no models were downloaded or copied.

## Not done / remaining
- No real microphone, speaker, room echo or real accents tested (PENDING, human).
- ASR word error rates on real speech were not re-measured; earlier numbers are in `VOICE_QUALITY.md`.
- The full 15-case interruption matrix was not re-run (6 cases above); remaining cases (preview stop, file preview, late name) have prior results in `RC02_REPORT.md`.
- The packaged `docket-voice` launcher requires models and ONNX Runtime that the package does not ship (by design, no large weights bundled).

## Launch commands
- Rebuild: `cd services/voice/runtime && PKG_CONFIG_SYSROOT_DIR=$PWD/../build/sysroot PKG_CONFIG_LIBDIR="$PWD/../build/sysroot/usr/lib/x86_64-linux-gnu/pkgconfig:$PWD/../build/sysroot/usr/share/pkgconfig" CARGO_TARGET_DIR=<dir> cargo build --release`
- Automated: `VOICE_RD_ROOT=$PWD/services/voice VOICE_RD_BIN=<dir>/release/docket-voice-rd DOCKETD_BIN=<dir>/release/docketd services/voice/.venv/bin/python -I services/voice/tools/kernel_voice_e2e.py OUTDIR`
- Human use (scratch data, needs a mic): `tooling/launch/kernel.sh up --sample` then start listening in the app, or `tooling/launch/kernel.sh voice [--mic ID] [--barge-in]`; `app/kivon-rc.sh` forwards to `tooling/launch/kivon-rc.sh`.
