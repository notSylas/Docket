# Open-source "Skydive alternative" audit: what Docket Live can reuse

Date: 2026-12-16. Isolated investigation; production Docket and the existing R&D are unchanged.

**Method and limits.** The four repositories were cloned as untrusted data (hooks, symlinks, submodules and LFS disabled) and read
at the pinned commits below. Nothing from them was installed, built or executed, and no permission was granted. Reading was
targeted at the audit topics, not line by line. "Tested" below means the project *says* it ran something, plus public GitHub CI
status; none of it was reproduced here. All four projects were one to two days old.

## Recommendation

**Do not adopt any of these applications. Borrow four patterns, and connect the existing voice runtime to `docketd`.**

1. **Voice is a client of `docketd`**, through the existing `app/docket-proto` crate (only `serde` dependencies) over its private Unix
   socket. That is the same authorized retrieval, abstention and citation path typed questions use. No new intelligence code.
2. **Speak only the final `result`, never `delta`.** `docket-proto/src/api.rs` documents deltas as unvalidated. Speak short phase
   cues ("Searching your documents") meanwhile. This costs first-audio latency; it protects the 95% strict-accuracy goal.
3. Cancellation needs nothing new: `docketd` cancels a task when the client connection is dropped (`docketd/src/api.rs`, drop guard),
   which is how the voice runtime already interrupts.
4. **Echo:** try the OS-level canceller (`module-echo-cancel`, WebRTC) as opendive does, before doing more in-process work.
5. Screen reading, pointing and input control are **out of scope** for the voice milestone. If they are ever wanted, start from
   Freefall's MIT Rust clients and its gate, as a separate project with its own review.

## Pinned sources

| Project | Commit | Licence | First commit | Commits / authors | Language | Public CI (recent runs on main) |
|---|---|---|---|---|---|---|
| [walidboulanouar/freefall](https://github.com/walidboulanouar/freefall) | `df37774d3d7c7da9dc87eb2af8f74bdb2ba6e594` | MIT | 2026-12-15 | 46 / 12 | Python core, Swift app, Rust Win/Linux clients | CI: 4 pass, 3 fail |
| [EschatiaLabs/localdive](https://github.com/EschatiaLabs/localdive) | `16be0deeb92bfdb5d0b32a6a77f1f50807538a38` | Apache-2.0 | 2026-12-15 | 101 / 5 | Python | 6 pass, 4 fail, 14 cancelled |
| [saadkamal/opensky](https://github.com/saadkamal/opensky) | `a0eab1ae52380d5a20ff2f8cadf282f932c38510` | MIT | 2026-12-15 | 331 / 33 | JavaScript (Electron) | CI: 9 pass, 6 cancelled |
| [BOT-HARI-01/opendive](https://github.com/BOT-HARI-01/opendive) | `9b29cd0bbe45348e5fd1a23856398e4893aade18` | MIT | 2026-12-15 | 40 / 1 | TypeScript (Electron) | CI: 16 pass, 3 fail |

## Capability matrix

| Topic | freefall | localdive | opensky | opendive |
|---|---|---|---|---|
| Audio capture/playback | Swift (AVAudioEngine); Python `sounddevice`. **Linux Rust client handles no audio** (protocol has `AudioIn` only) | `sounddevice`/PortAudio | Browser `getUserMedia` + AudioWorklet | ffmpeg subprocess and browser capture |
| Speech to text | Cloud default; optional on-device ONNX (Parakeet, Canary, Whisper), documented for the Mac app | sherpa-onnx Moonshine / SenseVoice, re-transcribes partials | Provider's own, or local whisper.cpp server | whisper.cpp server, DeepSeek or NVIDIA NIM |
| Speech synthesis | macOS `AVSpeechSynthesizer`, or cloud Live audio | sherpa-onnx Kokoro / Piper; VoxCPM optional | Cloud realtime audio | Cloud live audio |
| Echo cancellation | None found | **None** (stated in `docs/voice.md`) | Browser constraint `echoCancellation: true` | Browser constraint, plus Linux `module-echo-cancel` |
| Barge-in | Via cloud Live providers | RMS threshold + drops transcripts overlapping its own sentence; headphones advised | Provider server VAD | Provider server VAD; local task interrupt |
| Linux X11 | Rust client: XTest, XInput2, Composite; e2e under Xvfb | Supported (`pynput`) | Supported (`xdotool`) | Secondary |
| Linux Wayland | Portals + PipeWire **written but never run at runtime** (its own `clients/README.md`) | **Not supported** (X11/XWayland) | GNOME portal helper from source; Hyprland; niri/Sway local-only mode | GNOME 46 portals, the one backend its author calls validated |
| Accessibility | AT-SPI over `zbus` (Private mode only) | AT-SPI, AX, UIA | AT-SPI, AX, UIA | AT-SPI Python helper |
| Visual grounding | Element table ids, else pixel coordinates; optional Dexter pointer server | Pluggable grounding models (Deixis, Holo, UI-TARS) | Element map + Tesseract label match | AT-SPI first, Tesseract, then pixels |
| Streaming actions | Each command line runs as it streams, with replay de-duplication | Step loop; decision model picks an option | Batched steps through a guard | Action loop plus local command lane |
| Decision model | Separate "decider" scores risk; heuristic fallback | One-token-per-field classifier with fitted temperatures | None separate | None separate |
| Permission/confirmation | Deny rules, always-confirm keys, risk score, risky-name floor, client default deny, Esc twice | Word list and card-number check, confirm overlay, kill switch | Review of clicks/typing, re-checks the target pixels after approval, refuses no-effect repeats | Regex policy, approval required by default |
| Offline | Possible for planning and STT; default providers are cloud | **Designed local-only** (Ollama + sherpa-onnx) | Local mode with Ollama/Whisper | STT can be local; live voice needs cloud |
| Rust interop | **Native Rust crates** | None (subprocess or MCP) | None | None |

## Reuse matrix (exact paths at the pinned commits)

"Adapt" means copy with attribution and rework; "Idea" means reimplement, no code taken.

| Mechanism | Source path | Verdict | How it fits Docket | Integration risk |
|---|---|---|---|---|
| Run-each-streamed-item-once guard | freefall `src/freefall/brain/stream_guard.py` | Idea | Only if `docketd` ever replays stream chunks; our turn ids already reject stale output | Low |
| Don't let a caller choose where audio/frames go | freefall `src/freefall/safety/egress.py` | Idea | Rule for the voice service: engines and endpoints come from user config only, loopback by default | Low |
| Deterministic confirmation gate with name floor | freefall `src/freefall/safety/gate.py`; Rust port `clients/brain/gate/` with `tests/parity.rs` | Adapt **later**, only for desktop actions | Docket has no action executor today | Python-regex emulation crate comes with it; English-biased word lists |
| Python-to-Rust parity testing | freefall `clients/brain/gate/tests/parity.rs`, `clients/brain/lines/tests/` | Idea | Good method if the speech normaliser is ever ported to Rust | Low |
| X11/portal/PipeWire/AT-SPI clients | freefall `clients/linux/src/{x11,portal,portal_dbus,pw,atspi,atspi_dbus,input,monitor}.rs`, `clients/core/src/{safety,privacy,session}.rs` | Adapt **later** | Best starting point for Linux screen context in Rust | Wayland never run; 0 unit tests in `x11.rs`, `portal_dbus.rs`, `pw.rs`; needs Rust 1.85+, edition 2024 |
| Password fields never read; capture bound to pid + start time | freefall `clients/core/src/privacy.rs`, `clients/linux/src/atspi.rs` | Idea (adopt as requirements) | Acceptance criteria for any future screen feature | Low |
| Re-check the target after approval | opensky `app/controls/guard.js` | Idea | Same principle as Docket re-validating evidence versions before answering | Low |
| OS echo-cancel source, stale-module cleanup, restore defaults | opendive `src/voice/aec.ts` | Idea (small Rust reimplementation) | Cleanest next step for echo; `pactl` calls only | Changes the user's audio graph while running; must unload on crash |
| Barge-in without echo cancellation | localdive `src/localdive/session/duplex.py` (`_begin_speech`, `_token_overlap`) | **Do not reuse** as a safety mechanism; possible secondary filter | Level threshold and text overlap can drop a real "no" that repeats our words | Can lose negations |
| Self-hosted-only endpoint rule, no redirects | opensky `app/local-services.js` | Idea | Already true of the voice runtime (hard-coded loopback) | Low |
| Calibrated one-token decisions | localdive `src/localdive/decide/` | Do not reuse | Docket's deterministic computation and validators are the decision layer | Its own docs: calibration data contains no GUI data |
| Portal session with restore token | opendive `src/platform/portal.ts`; opensky `app/gnome-portal.py` | Idea, later | Reference for GNOME Wayland behaviour | Persisted grants are sensitive; store 0600 and make revocation obvious |
| Voice command lane for "stop" | localdive `src/localdive/voice/commands.py` | Idea | A local "stop" phrase that interrupts without a model call | Needs echo cancellation first |

**Already covered by our own runtime** (no reason to import): native capture/playback, resampling, Silero VAD, endpointing, sentence
chunking, stale-turn rejection, socket-level cancellation, WebRTC/SpeexDSP cancellers, deterministic speech normalisation with
verification. I found no check in what I read, in any of the four, that spoken figures match the answer.

## Dependencies and licensing obligations (not legal advice)

| Item | Obligation / status |
|---|---|
| MIT code (freefall, opensky, opendive) | Keep the copyright and licence text with any copied code. Record source path and commit |
| Apache-2.0 code (localdive) | Keep licence and notices, state changes; includes a patent grant |
| freefall Rust deps | `x11rb`, `zbus`, `jpeg-encoder`, `tungstenite`, optional `pipewire` (needs `libpipewire`, clang). Its `clients/deny.toml` allows permissive licences only; `zbus` 5.13.2 carries three "unmaintained" RustSec notices it ignores |
| freefall local STT | `onnx-asr` with Parakeet/Canary/Whisper conversions from third-party repositories: **model licences not checked here** |
| localdive voice models | Moonshine MIT (per its docs); SenseVoice "custom"; Kokoro Apache-2.0; Piper voices "per model card" (**unverified**); Deem-4B Apache-2.0 (model page tag confirmed) |
| sherpa-onnx TTS with Kokoro/Piper | These voices normally rely on espeak-ng data (**GPL-3.0**). Same open question as in our `REPORT.md`; not resolved |
| opensky / opendive | Electron, `koffi`, `ws`, `dbus-next`, Tesseract data: no need to ship any of it |

## Risks common to all four
* Very new code that drives the mouse and keyboard; expect churn. Pin commits and re-review before copying anything.
* Permission gates are mostly **English word lists and regexes**. They are a last line, not authorization.
* Screen and accessibility text is untrusted input to a model: prompt injection from page content is a live risk for any of these.
* Defaults in freefall, opensky and opendive can send audio and screenshots to cloud providers.

## Smallest implementation path

1. `DocketAnswerer` in `voice-rd/runtime` implementing the existing `Answerer` seam with `docket-proto` (`/v1/ask`, `stream: true`):
   map `Phase` to a short cue, ignore `Delta`, speak `Result.answer` through the normaliser; speak abstention plainly; show citations
   on screen. History goes in `AskRequest.history`; scope stays a typed/UI choice, never inferred from speech alone.
2. Transcript confirmation for risky input: when `stt_correct` raises a flag (possible crore/core, fifteen/fifty), show it and ask
   before sending.
3. Parity check on real documents with a scratch profile: the same question typed and spoken must give the same `AskResult`.
4. Echo: add opt-in `module-echo-cancel` and validate on loudspeakers with a person talking.

Steps 1-3 touch no production code. Nothing here changes retrieval research, the deterministic foundation, authorization or sealed
qualification questions.
