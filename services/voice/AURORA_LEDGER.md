# Project Aurora ledger (2026-12-18) - for resuming in another session

State: all uncommitted on feat/pdf-table-recovery. Candidate C d030b20 untouched. No real library, sealed data or production default touched.
Qwen generations (scratch alpha `generations.jsonl`, router + engine): 34 of the 60 authorized. Tests: python 129, voice runtime 30, desktop 159.

| Workstream | Done and exercised | Files | Not done / untested |
|---|---|---|---|
| A recognition | wake-prefix doubt no longer leaks into the command (`command_words`); whisper `-t 16` (0.56 s -> 0.37 s for a 2.5 s clip, measured); provisional previews (`--partials on`, Parakeet window re-decode, 1 at a time, event `partial`, desktop "Hearing (provisional)"); `alpha.sh diag` / `tools/voice_diag.py` | runtime pipeline.rs main.rs frontend.rs engines.rs; tools/voice_diag.py; desktop alpha.rs ui.rs | previews never run with live audio; Indian-English accuracy unmeasured; no new endpointing change |
| B speech | generalized composer `tools/speech_compose.py` (inventories, short lists, long prose, refusals, fail-closed on figures); difference + percentage + note sentences in speech_plan.rs; voice choice `alpha.sh voices`, `--tts/--voice`, desktop Voice menu | tools/speech_compose.py norm_worker.py; speech_plan.rs pipeline.rs; app/alpha.sh | no human listening; web summaries not composed specially |
| C orchestration | typed questions now go through the gateway (desktop talks to the gateway socket; `/v1/tasks` shim keeps Stop working); context turns skip the router model; 0.5 s timed acknowledgment (earlier) | kivon/tasks.py wire.py gateway.py; app/alpha.sh | full duplex, barge-in with a person, echo tests with real speakers: not done |
| D context | `kivon/context.py` Working state from cited rows (never prose): difference/percent/compare, measure switch with synonym disclosure, new row, clarify, offers, go back / continue / something else / forget calculation; revoked sources dropped; stored per conversation (no figures) | kivon/context.py conversations.py | only table-shaped evidence is understood; prose documents get document-level suggestions only |
| E desktop | conversation store + menu (new/switch/rename/delete confirm), restore on start, Voice menu (start/stop what it owns, mic, voice, proactivity, wake), provisional line, spoken wording caption | alpha.rs ui.rs backend.rs | spoken wording is not stored with a conversation; menus not exercised by clicking; real voice start not run (the founder's companion holds the mic) |
| F proactivity | grounded `ideas`, pending offers, decline memory, dedup; no profit claim | context.py | unsolicited offers (Rust `suggest`) still comparison-only |

Next: human test of voice start from the desktop, partials, wake; then Indian-English recordings; barge-in with a person; store spoken wording; prose-document suggestions.
Investigation (S1, public docs only): Moshi 7B needs ~16 GB bf16 / ~8 GB int8 and PersonaPlex is a 7B Moshi derivative with no stated VRAM figure and gated weights, so neither can share a 16 GB GPU with Qwen3:14b; ROCm support is unverified. Not adopted.

## Phase II (2026-12-18) - passes 1 and 2
Qwen generations: **42 of 60 used** (34 before Phase II; 8 in Phase II: prose follow-up smoke 3+2, arithmetic trace 3; the first-pass inventory/endpoint calls used 0). 18 remain, about 10 reserved for the founder's integrated test.
Tests: python 159 (2 skipped), voice runtime 32, desktop 160. Release docket-app rebuilt (the founder's running copy is the old binary until restarted).
Done and exercised (details and numbers in voice-rd/AUDIO_PATH_RESULTS.md and SPEECH_MODEL_INVESTIGATION.md):
- Audio path, simulated: `aec-sim` subcommand + `tools/aec_sim_eval.sh`. Speex keeps the user's words over loud assistant echo (4 delay/gain conditions); no canceller garbles them; WebRTC corrupts user speech in double talk, so it must not back barge-in. Real room/speakers/person: PENDING (founder).
- Provisional text: replay tool `tools/partial_replay.py`; 8 s window lost words from long utterances, window now 20 s (runtime `Preview::WINDOW`). Live audio: PENDING.
- Device loss: capture silence for 2 s -> `audio_lost`/`audio_restored` events -> desktop "Microphone: ..." line. Real unplug: PENDING.
- Turn ownership: new unit tests (stale producer rejected, blocked producer released by flush, bounded queue).
- Speech: faithfulness check on composed wording (figure association, direction, entity order, negation); fallback path no longer narrates provenance footers, paths, internal ids, failure text, links or numbered source markers; web answers say "The sources are on your screen."
- Percentage guard (same measure/unit, engine difference must equal first-second, zero base refused).
- Memory: spoken wording + interrupted flag stored per turn (runtime -> `POST /v1/kivon/spoken`), shown in the desktop (restored screenshot app/alpha/screenshots/08-spoken-wording-restored.png, rendered by the real debug app; not clicked). Store: per-process lock, unique temp file + fsync, corrupt files set aside, id mismatch refused; tests for concurrent writers, corruption, restart, delete, path-like ids.
- Prose context: `Working.sections` (topic in the user's words, source, original question; no passage text saved) + in-memory passages. Follow-ups: exceptions, who it applies to, what happens if, go back to <section>, compare with the other agreement, explain, "what else should I investigate / am I missing" with suggestions tied to words in retrieved passages. Live on the scratch alpha: first turn and the context-routed "exceptions" ask reached the real engine (it abstained honestly); the suggestion reply was produced before the final wording fix, so the final wording is unit-tested only.
- Latency: a single two-operand arithmetic question is one engine generation (about 5 s) plus 1.4 s retrieval; the 24.7 s earlier is not reproduced warm. Likely cause is a cold model load (Ollama unloads after 5 idle minutes; engine calls use the default keep-alive). Added opt-in `--keep-warm MINUTES` to the gateway (empty requests only; `alpha.sh start` passes 20, `--no-warm` disables). Not measured cold, because evicting the model would have disturbed the shared GPU.
- Soak: 150 rounds, 0 failures, no memory/fd/thread growth; stale socket after kill -9 rebinds. `alpha.sh prefs [show|clear]`; `tools/speech_samples.py record|score` for your own recordings; `tools/compat_probe.py`.
Not done: full-duplex/barge-in with a person; Indian-English accuracy (needs your recordings via speech_samples.py); worker-kill recovery; playback-device loss and sample-rate change handling; speaking-rate setting (engines expose none through the runtime); mic/proactivity persisted as durable preferences beyond the voice choice; old-vs-new TTS audio sample pairs (no listening possible); desktop task centre, conversation search, Clipy/AREC import, connected-mode follow-ups beyond the existing tests (live web not authorised); real-GUI clicking.
Next human steps: see app/alpha/README.md "Phase II test".

## Release candidate 01 (2026-12-18) - checkpoint
Full report: voice-rd/RC01_REPORT.md. Start: app/kivon-rc.sh. Manifest: voice-rd/RC_MANIFEST.json.
State: all uncommitted on feat/pdf-table-recovery; Candidate C untouched. Qwen: 51 of the new 100 used. Run Python tests only with tools/run_tests.py (blocks the model).
Done: GPU turbo-q5 recogniser (held-out WER 1.6% vs 2.8%, 7.4% vs 14.1% at 5 dB); source revocation enforced; private-mode routing fix; "3.30 pm"; desktop prefs/search/preview/diagnostics; launcher fixes; spoken, typed, connected, cancellation, recovery and soak exercised on scratch data.
Next: founder acceptance (report section 16); then streaming recognition (Parakeet EOU probe), endpointing, task view, single-file deletion not retiring a document (engine behaviour, needs a decision).

## RC 02: completion and hardening (2026-12-18)
Full report: voice-rd/RC02_REPORT.md. Start: app/kivon-rc.sh. All uncommitted on feat/pdf-table-recovery.
Done: document removal (worker/daemon/gateway/desktop); Supertonic 3 voices and speaking rate; spoken wording fixes; Nemotron streaming previews; self-echo guard and turn-taking fixes; rule routing for plain library questions.
Qwen: about 108 of 100 used (router calls included): OVER BUDGET; no further generative runs without a new allowance.

## 2026-12-18 Architecture correction (after founder session on RC02)
Report: CORRECTION_REPORT.md. Context may complete, never replace, the user's words; observations/recommendations; reply styles;
wake name / "stop" during playback (runtime, simulated only); generation counter. Uncommitted. Model-backed behaviour unverified.
Qwen: 1 accidental generation (scratch script shadowing `concurrent`); new allowance not yet granted.
