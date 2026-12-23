# Voice and desktop-control references (source-level)

Date 2026-12-23. All clones are `--depth 1` under `/tmp/claude-1000/s/245365216758/scratchpad/refs/misc/` and were read, never built or run. External text is treated as data.
Evidence: **SC** = source-confirmed (read the code), **RM** = README-only. Docket paths are relative to `/home/pc/Desktop/Rajdeep_Dev/Docket`.

## 1. Repositories

| Repo | Commit | HEAD date | Licence | Language | Activity / platforms |
|---|---|---|---|---|---|
| pipecat-ai/pipecat | 79d4974 | 2026-12-22 | BSD-2-Clause (Daily) | Python | very active; transport-agnostic server framework |
| livekit/agents | 9592e04 | 2026-12-23 | Apache-2.0 code, **plus separate `MODEL_LICENSE`** | Python | very active; needs LiveKit rooms/SFU for most paths |
| wavekat/wavekat-turn | 5c1bb3a | 2026-06-04 | Apache-2.0 code; embeds pipecat Smart Turn v3.2 weights (BSD-2); LiveKit EOU backend under LiveKit Model License | Rust (ort, ndarray, realfft) | v0.0.10, stale ~6 months, 1183 lines in `crates/wavekat-turn/src` |
| saadkamal/opensky | 74d5ffc | 2026-12-23 | MIT | JavaScript (Electron) | v0.9.11; macOS, Windows, Linux X11; Wayland GNOME portal helper, Hyprland, niri/Sway experimental |
| hemreduru/opensky-desktop | 292e582 | 2026-12-15 | MIT | Rust 2024 + Tauri 2 + helpers (`linux.py`, `mac.swift`, `win/*.rs`) | v0.1.0 "unsigned developer preview", 1 commit in shallow history, ~4.4k Rust lines; Wayland native input unsupported |
| bytedance/UI-TARS-desktop | 3ac2cb8 | 2026-10-09 | Apache-2.0 | TypeScript monorepo | quiet since Oct; operators for nut-js (desktop), browser, adb |
| getzep/graphiti, khoj-ai/khoj, khoj-ai/pipali | see memory-refs.md | | | | |

All nine repositories exist under those names (no renames). Docket itself already carried a prior audit of opensky-class projects: `services/voice/REUSE_AUDIT.md` (2026-12-16). This study adds source-level findings on turn detection and on opensky-desktop's Rust shape; it does not contradict that audit.

## 2. Docket baseline (what we compare against)

- Voice runtime `services/voice/runtime/src/`: `turn_policy.rs` (pure arithmetic: `classify_ending`, `adaptive_end_frames`, `is_noise_burst`, `Phase` machine Idle/Listening/Endpointing/Thinking/Speaking/Interrupted with `legal()` table, `TurnTiming`), `pipeline.rs::run_turn`, `audio.rs` (CPAL, flush on interruption, stale-turn audio rejected, volume duck), `aec.rs` (speex/webrtc via system libs, `aecsim.rs` simulation), `engines.rs` (whisper/sherpa/Kokoro; `TurnModel` at line ~198 = Smart Turn called **through a Python server** `tools/turn_server.py`, "used only to wait longer, never to cut anyone off").
- `ort = =2.0.0-rc.10` is already a dependency of the voice runtime (Silero VAD path).
- Cancellation to the brain: dropping the client connection cancels the `docketd` task (REUSE_AUDIT item 3).
- Computer control `services/computer-control/`: `validate.rs` (whole-batch, all problems listed), `exec.rs` (`execute`, per-step revalidation, `Outcome`, `CancelToken`), `contract.rs` (Snapshot hash, Target identity, `ApprovalToken` bound to batch digest, fail-closed `Policy`), `atspi_shape.rs` (AT-SPI JSON to `UiNode`), `mock.rs`, `tests/zero_wrong_action.rs`. Mock-only; no real backend; FNV-1a digest placeholder.

## 3. VOICE

### 3.1 Turn detection model: Smart Turn v3.2 (via pipecat, wrapped by wavekat-turn)  [SC]
- pipecat ships `src/pipecat/audio/turn/smart_turn/data/smart-turn-v3.2-cpu.onnx`: **8,679,182 bytes** (~8.3 MB, int8). Runtime onnxruntime CPU, sequential execution, `local_smart_turn_v3.py`. Input: Whisper-style log-mel (`_whisper_features.py`), 16 kHz, up to 8 s, output one sigmoid probability "turn complete". Defaults in `base_smart_turn.py`: `STOP_SECS=3` (silence fallback), `PRE_SPEECH_MS=500`, `MAX_DURATION_SECONDS=8`.
- wavekat-turn re-implements the front end natively in Rust: `crates/wavekat-turn/src/audio/pipecat.rs` (744 lines) with `N_FFT=400`, `HOP_LENGTH=160`, `N_MELS=80`, `N_FRAMES=800`, 8 s ring buffer, front-padding of short audio, `realfft` STFT, mel filterbank, `include_bytes!` of the model, `ort::session::Session`. It has a mel parity test against numpy golden files (`MEL_TOLERANCE 0.05`, `mel_report`). README claims ~12 ms CPU per prediction and ~8 MB; this is **RM** (not measured here).
- `controller.rs::TurnController` (100 lines): `push_audio`, `predict`, `reset`, and **`reset_if_finished`** soft reset: on VAD speech-start the audio buffer is kept if the previous prediction was `Unfinished`, so the next prediction sees the whole accumulated turn. `TurnState` = Finished / Unfinished / Wait.
- Licences: pipecat code BSD-2; Smart Turn weights BSD-2 per wavekat README; wavekat-turn Apache-2.0. Redistribution needs both notices. The WaveKat language fine-tunes are fetched at runtime from Hugging Face (`wavekat/smart-turn-ONNX`); their weight licence was not verified from source here, so treat as **unverified** and do not bundle them.
- **Runs in Rust over ONNX: yes, already proven by wavekat-turn.** Docket's runtime already links `ort` and CPAL, so the Python `turn_server.py` hop is removable.

Decision **ADAPT** (confidence high on feasibility, medium on gain). Port the `audio/pipecat.rs` mel front end and `TurnController::reset_if_finished` semantics into `services/voice/runtime/src/engines.rs::TurnModel` (replace the Python server), keep Docket's rule "turn model only extends waiting, never cuts off". Do not depend on the `wavekat-turn` crate directly: version 0.0.10, a single maintainer, stale, pins its own `ort` (version clash with Docket's pinned `=2.0.0-rc.10` is likely; unverified). Copy with Apache-2.0 attribution, verify mel parity against Docket's existing Python features on the voice eval set before switching. Gate: Docket's endpoint-latency and false-cut metrics in `services/voice/bench` / `measure.rs`.

### 3.2 LiveKit text turn detector  [SC for licence]
- `livekit-plugins-turn-detector`: `HG_MODEL="livekit/turn-detector"`, `ONNX_FILENAME="model_q8.onnx"`, revisions `v1.2.2-en` and `v0.4.1-intl`; text-in (ASR transcript plus conversation history, HF tokenizer), onnxruntime CPU. wavekat README quotes ~400 MB and ~25 ms (**RM**).
- `MODEL_LICENSE` (read): LiveKit models may be used **only together with the LiveKit Agents framework, not standalone or with any other framework**. The plugin's pyproject says Apache-2.0 for code, but the weights are not.
Decision **REJECT** (confidence high). Licence forbids use outside LiveKit Agents; 400 MB for a transcript heuristic Docket already approximates in `turn_policy.rs::classify_ending`. Revisit only if a permissive text-EOU model appears.

### 3.3 Interruption / barge-in / cancellation propagation
**pipecat**  [SC]
- `frames/frames.py:1613 InterruptionFrame(SystemFrame)`; any processor may `broadcast_interruption()` (`processors/frame_processor.py:1048`), which sends the frame both upstream and downstream. System frames bypass data queues, so interruption cuts queued work.
- `transports/base_output.py:537-563`: on `InterruptionFrame` the output sender `handle_interruptions` drains the audio queue and the clock queue but **keeps uninterruptible frames** (`UninterruptibleFrame`, `interruptible` flag, chunking preserves the flag). Useful pattern: some speech (a confirmation, a safety warning) survives barge-in.
- `CancelFrame` is a separate hard-stop path (processor `_cancelling` flag drops further frames, `INPUT_TASK_CANCEL_TIMEOUT_SECS=3` guards swallowed cancellations).
- User turn start/stop are pluggable strategies (`turns/user_start/*`: VAD, min-words, transcription, wake-phrase; `turns/user_stop/*`: speech-timeout, smart-turn analyzer, eager/speculative stop with `UserTurnResponseCancelFrame`/`EagerEndOfTurnCancelFrame`, `speculation_gate.py`). `min_words_user_turn_start_strategy.py` is the "don't interrupt on a cough" rule; `eager_*` starts the LLM before the turn is surely over and cancels if the user resumes.

**livekit agents**  [SC, partial]
- `voice/endpointing.py::DynamicEndpointing`: EMA (alpha 0.9) of between-utterance and between-turn pauses adapts min/max endpoint delay per user, with `immediate_interruption_delay`.
- `voice/agent_activity.py`: `_false_interruption_timer`, `_on_false_interruption`, option `resume_false_interruption`, `min_interruption_duration`, `min_interruption_words`, per-speech `allow_interruptions`. A false interruption (noise that stops TTS) resumes the paused speech after a timeout instead of dropping the reply.
- `inference/interruption.py` is an adaptive interruption detector that calls a **remote service** (aiohttp/ws) - not reusable offline.

**Mapping to Docket.** `turn_policy.rs::Phase` already has Interrupted and the legal table; `audio.rs` flushes on interruption and rejects late audio from a cancelled turn; `docketd` cancels on connection drop. Gaps worth taking:
1. Uninterruptible speech class (pipecat): needed for approval prompts and safety confirmations read aloud. **ADAPT idea**, small change in `speech_plan.rs`/`audio.rs`. Confidence medium-high.
2. False-interruption resume (livekit): when `is_noise_burst` or `is_own_voice` rejects an interrupt after audio already ducked/paused, resume instead of silence. **ADAPT idea**, confidence medium. Docket currently ducks volume (`audio.rs` line ~64), so a resume is cheap.
3. Dynamic endpointing EMA (livekit `DynamicEndpointing`): per-user adaptation of `adaptive_end_frames` bounds `MIN_END_FRAMES..MAX_END_FRAMES`. **DEFER**: needs a labelled human-speech set to prove gain; Docket has simulated evals only (RC reports say human mic tests pending).
4. Eager/speculative generation with cancel (pipecat): **DEFER/REJECT for now**. Docket speaks only the final validated `result` (accuracy rule), so speculation would waste Qwen generations that the project budgets.
Whole frameworks: **REJECT** pipecat and livekit agents as dependencies (Python, own pipeline/frame model, transport-oriented; contradicts the Rust-owned runtime direction). Pipecat BSD-2 allows copying ideas freely.

## 4. DESKTOP

### 4.1 opensky (Electron, MIT)  [SC]
Docket's `computer-control/ARCHITECTURE.md` already records the model taken from it. Source confirms and adds adapter facts:
- Guard logic: `app/controls/guard.js` (1,582 lines): `mutates`, `signature`, `repeats` (refuses no-effect repeats), `redrawn`, `sameWindow`, `elsewhereNow`, `expectedState` (radio/tab stay selected, toggles flip), `needsReview`; comment "A model cannot grant itself permission with a 'confirmed' flag" and "Unknown targets get the same review as explicitly sensitive ones".
- Pointer takeover detection: `app/input-guard.js::watchMovement/movedDuringAction` (limits 5/10/16 px by mode, drift cap 64 px, 25 px/s allowance).
- One-window grant: `app/window-only.js` (`requireWindow`, `sameRect`, `windowNumber`, never resolves by title) and `SECURITY.md` paragraph "One window only": selection, process identity, accessibility tokens and geometry held in memory; Stop and quit clear the grant; foreground checked both sides of each capture; "A window can still display private data... The operating system can change focus between a check and a key event" (honest TOCTOU statement matching Docket's doc). Session revocation: tray Stop cancels pending work, cannot undo delivered input.
- Linux adapter `app/controls/linux.js` (369 lines): an embedded **Python helper** (python3-dbus + python3-xlib) speaking the AT-SPI D-Bus wire protocol directly (`org.a11y.atspi.Accessible/Component/Action`, role/state bit constants, 150 ms call timeout, identity = sha256 of bus owner + path, `_NET_ACTIVE_WINDOW` + `_NET_WM_PID`, X11 `translate_coords` occlusion test, privacy regex PRIVATE that drops text/value/title). The role/state numeric table and the `unobstructed` hit-test idea are the reusable facts.
- Windows UIA: `app/controls/windows-helper.cs` (380) + `windows.js`; macOS AX: `mac.js`, `window-mac.js`. Wayland: `app/gnome-portal.py`, `app/wayland.js`; docs state Wayland unsupported for window-only mode.
Decision: **ADAPT (ideas and constants), REJECT (code reuse as code)**. Reason: JavaScript/Python helpers cannot be linked into a Rust crate. MIT permits copying with the copyright notice, but the useful parts are small: (a) AT-SPI role/state integer tables and the "defunct/iconified/stale" exclusion mask (`DEAD`, `EXCLUDED`) to feed `atspi_shape.rs`; (b) `unobstructed` occlusion hit-test and active-window/pid/class self-exclusion; (c) the repeat-with-no-effect refusal and expected-state rules for `Expectation` defaults; (d) the one-window grant semantics for Docket's selected-window permission. Confidence high (SC). Licence MIT: keep notice in any derived constants/tests.

### 4.2 opensky-desktop (Rust + Tauri, MIT)  [SC]
- Workspace: `crates/opensky` (engine, computer, codex, speech, ipc, platform), `crates/bridge` (stdio MCP server), `desktop` (Tauri). Deps are thin (`serde`, `tokio`, `png`, `interprocess`, `windows` 0.62 on Windows). **No `atspi`/`zbus`/`x11rb`/libei crate**: Linux and macOS go through helper processes (`platform/linux.py` via `/usr/bin/python3 -I -c`, `platform/mac.swift`, structured JSON on stdin, "never a shell command"; `platform/unix.rs::exchange` with mpsc timeout).
- `engine.rs`: `Permit(Arc<AtomicBool>)` with `check()`/`revoke()`; "A cancelled permit is never reopened. Resume obtains a fresh Session." This is the same shape as Docket's `exec.rs::CancelToken` - Docket's is equivalent; one real difference worth copying is that the permit is passed to the **driver** (`Driver::apply(..., permit)`, `Computer::dispatch(..., permit)`) so the backend itself rechecks revocation immediately before the OS call.
- `computer.rs::Step::check`: `deny_unknown_fields`, coordinates normalised 0..1000, text <=500 chars with no control characters, key allow-list (`enter, tab, escape, arrows, home/end, page_*, find, location, select_all`), per-gesture field exclusivity (text only with Type, lines only with Scroll, scroll |lines|<=12). `Step::point(bounds)` maps 0..1000 into window bounds with overflow checks. `unchanged(before, after, step)`: stale-frame check comparing a 7-px sparse grid, tolerance 35 per channel, rejects if >2% changed or the click neighbourhood changed (pixel-based, **not** an identity check).
- Platform: Windows has real Rust (`platform/win/capture.rs` Windows Graphics Capture, `visual.rs`, UIA via `windows` crate; 304+249+113 lines). Linux is X11 + AT-SPI **via Python helper**; native Wayland general input unsupported (README).
Decision: **ADAPT** for (1) `Step::check` input-hygiene rules into `validate.rs` (control-character ban, text length cap, per-gesture field exclusivity, `deny_unknown_fields`), (2) permit passed to backend `dispatch`, (3) the stale-frame pixel check as a **fallback only** for screenshot-grounded steps (Docket's policy says pixel perception is secondary). **REJECT** the Linux/macOS helper architecture: spawning system python3 contradicts "Python as specialized capability" and adds a dependency on python3-dbus; Docket should use the Rust `atspi` + `zbus` crates (unverified here, not cloned) for the real backend. **REUSE** nothing as a dependency: `publish = false`, preview quality, one author. Windows `windows`-crate capture/UIA files are the only substantial Rust platform code; reusable later (MIT) when a Windows backend is scheduled. **DEFER** Windows. Confidence medium-high (SC).

### 4.3 UI-TARS-desktop (Apache-2.0)  [SC partial]
- Action representation: model emits text `Thought: ... Action: click(start_box='(x,y)')`; `packages/ui-tars/action-parser/src/actionParser.ts` parses to `PredictionParsed { thought, reflection, action_type, action_inputs { start_box, end_box, content, key, hotkey, direction, start_coords, end_coords } }` (`shared/src/types/agent.ts`). Coordinates are model-space; `smart_resize`-style rounding with `IMAGE_FACTOR`, then scaled by factor and `scaleFactor` (DPR) to physical pixels (`ScreenshotResult.scaleFactor`).
- Operators: `operators/nut-js/src/index.ts` executes action types (`click/left_click/left_single/left_double/double_click/right_click/middle_click/drag/select/type/hotkey/press/release/scroll/wait/mouse_move/hover`) using nut-js; `browser-operator`, `adb`, `browserbase` exist. Pure pixel-coordinate grounding with no accessibility identity, no batch validation, no revalidation.
Decision: **REJECT** as an executor design (pixel-only, TypeScript, no safety model; opposite of Docket's identity-bound targets). **ADAPT (ideas)**: (a) the coordinate normalisation/resizing math, only if Docket ever uses a vision-grounding model for apps without an AT tree; (b) the action vocabulary as a checklist for `ActionKind` completeness (drag, hotkey, press/release, wait). Confidence high.

### 4.4 Reusability summary for `services/computer-control`
| Item | Source | Licence | Verdict |
|---|---|---|---|
| AT-SPI role/state integer constants, stale/defunct mask | opensky `app/controls/linux.js` | MIT | ADAPT (data only, keep notice) |
| Occlusion hit-test, active-window + pid self-exclusion | same | MIT | ADAPT idea |
| Repeat-with-no-effect refusal, expected state rules | `app/controls/guard.js` | MIT | ADAPT idea (partly present) |
| Step hygiene (`deny_unknown_fields`, ctrl-char ban, key list) | opensky-desktop `computer.rs` | MIT | ADAPT |
| Permit given to backend dispatch | opensky-desktop `engine.rs` | MIT | ADAPT |
| Stale-frame pixel diff | opensky-desktop `computer.rs::unchanged` | MIT | ADAPT as fallback |
| Windows capture/UIA Rust | opensky-desktop `platform/win/*` | MIT | DEFER |
| Linux/mac helper processes | both | MIT | REJECT |
| Pixel-coordinate action parser/executor | UI-TARS | Apache-2.0 | REJECT; vocabulary check only |
| Wayland input | none solves it | n/a | No reusable code: opensky itself says unsupported or portal-dependent; Docket stays X11 + AT-SPI DoAction, with portal RemoteDesktop/libei as a future, user-granted option |

## 5. Decision table

| Mechanism | Verdict | Confidence | Evidence |
|---|---|---|---|
| Smart Turn v3.2 in Rust (wavekat mel + ort) | ADAPT | high | SC |
| wavekat-turn as crate dependency | REJECT | medium | SC (stale, v0.0.10, ort pin risk unverified) |
| LiveKit EOU text model | REJECT | high | SC (MODEL_LICENSE) |
| `reset_if_finished` soft reset | ADAPT | high | SC |
| pipecat uninterruptible speech | ADAPT | medium-high | SC |
| livekit false-interruption resume | ADAPT | medium | SC |
| livekit DynamicEndpointing | DEFER | medium | SC; needs human audio |
| pipecat/livekit as frameworks | REJECT | high | SC |
| opensky guard/linux constants | ADAPT (ideas/data) | high | SC |
| opensky-desktop step hygiene, permit-to-backend | ADAPT | medium-high | SC |
| opensky-desktop Windows Rust backend | DEFER | medium | SC |
| UI-TARS executor | REJECT; vocabulary ADAPT | high | SC |

## 6. Caveats
- No benchmark was run; CPU/latency figures for Smart Turn and LiveKit EOU are README claims (RM).
- Weight licences: pipecat Smart Turn v3.2 BSD-2 is stated by wavekat README, not re-verified at the HF repo; WaveKat fine-tune weights licence unverified; LiveKit weights are restricted (read).
- `atspi`/`zbus` crates were not cloned or assessed here.
