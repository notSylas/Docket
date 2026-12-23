# Product integration report (2026-12-23)

No model, Ollama or generation call was made by this work (scripted and stand-in models only). Every test below states what is simulated.
The canonical ledger `research/ledgers/docket-generations.jsonl` was not written by this work; it grew during the session from other
agents' real-model runs (lines 151 onward, `run_real.py`), which is outside this report.

## 1. Voice (commit 9683ca8) - done in code, needs a human mic/speaker test
- Default answerer is now `kernel` (was `docket`, the KIVON gateway with its own history). A voice turn is `POST /v1/kernel/turns`
  with `channel: voice` and no conversation id, so it continues the session's current conversation exactly as the desktop does
  (the desktop names the id it learned; both land in `kernel/conversations/<id>.json`). `--conversation ID` joins a named one. The legacy
  `--answerer docket` still exists and still has its own store; it is no longer the default.
- Wired into the live path: `PhaseMachine` (Idle/Listening/Endpointing/Thinking/Speaking/Interrupted, illegal steps are refused and
  logged as `phase_rejected`) and `TurnTiming` (speech start/end, endpoint, ASR, intent, first token, first audio; one `turn_timing`
  record per turn in the session log). Hooks: speech start, utterance accepted, barge-in, stop, turn end, first synthesized audio.
- Uninterruptible speech (pipecat idea): kernel notices that say a task is waiting for approval become `Say::Approval`; synthesized whole
  on their own cancel token and queued as protected audio. A barge-in flushes everything except it; an explicit "stop" (name+stop, a
  dismissal) uses `flush_all`. A prompt that has begun is heard in full.
- Tests (voice runtime 54 -> 61): player protected-audio unit tests; two end-to-end tests of `run_turn` with scripted STT/TTS/answerer,
  synthetic audio and a thread standing in for the loudspeaker (phase walk, timing record, protected prompt survives barge-in and not
  stop); kernel test `voice_and_desktop_turns_are_one_conversation_in_one_store`.
- SIMULATED: all audio. NEEDS A HUMAN: real microphone/speaker timing, whether a protected prompt feels right when the person talks
  over it, echo behaviour while a protected prompt plays (not simulated), the false-interruption resume (not implemented).

## 2. Computer control (commit 6b821e5) - wired, mock only
- `computer.act` is a kernel tool (registry 38, contracts 11), off unless `DOCKET_KERNEL_COMPUTER=fixture`; any other value makes the daemon
  refuse to start (no real backend exists). Needs `actions` on. The planner never sees it; steps come from a client over
  `/v1/kernel/computer/{windows,window,view,propose}` after a person selects one window; `DELETE .../window` revokes.
- Goes through the existing gate: journal proposal, SHA-256 digest bound approval consumed by the local approval control (single use,
  expires), `may()` allows only the exact selected app+window, whole-batch validation (every problem listed), preview at proposal
  against the same snapshot hash, revalidation before every input, per-step post-condition, cancellation between steps, journal
  states (an interrupted batch is `outcome_unknown`, never "not done"), revoke voids waiting proposals and stops a running one.
- Step hygiene in `validate.rs` (opensky-desktop ideas, MIT notice in `services/computer-control/NOTICE`): unknown fields refused, per
  gesture exclusive fields, control characters and over-long text refused, scroll bounded, key allow-list.
- Tests: crate 63 + 2 hygiene; `tests/computer.rs` 7 (off by default, approved batch lands only on the named field, bad batches refused
  whole, window changed after preview, target disabled mid-batch, unmet post-condition, revocation).
- REAL VERIFICATION NOT DONE: no X11/AT-SPI backend exists in the crate, no GUI toolkit is installed for a disposable app (no tkinter,
  no PyGObject, no xdotool/xterm). A vendored Xvfb exists but there is nothing real to drive. Everything is the simulated application.

## 3. Desktop (commit 8469283) - verified on its own display
- `npm ci --offline` works from the cache; `npm run build` and `npm test` (6/6) pass; the test build of the Tauri window
  (`--features shots`, separate target dir) builds offline in 43 s.
- Launched on its own Xvfb `:97` (never `:0`), HOME/XDG redirected to scratch, against the real `docketd` binary, a scratch worker
  (the kernel test worker plus a worker-side `answer_outcome`) and a scripted model server. The window drove itself with a script.
- Rendered labels (screenshots in this folder): complete -> "Complete."; partial -> "Partial answer: not every check passed...";
  abstained -> "Not answered: the evidence did not support an answer."; general model answer -> "General answer from the model, not
  checked against your documents." and no outcome label; stopped slow turn -> "Cancelled." and the late scripted reply never appeared
  9 s later; the next turn after the cancel was "Complete.".
- Shutdown: app exited 0 (22 s run); `docketd` exited 0 on SIGTERM in 0.01 s, socket removed, scratch worker gone; no process
  referencing the scratch tree or `:97` afterwards.
- NOT DONE: the approval dialog was not exercised in this run (earlier Renaissance runs did); the production launcher binary
  (`target/release/docket-kivon`, built 2026-12-20) was not rebuilt or launched, only the scripted test build; no Windows/macOS.

## 4. Obscura (commit a653444) - still off by default
- Real binary, local fixtures only, `cargo test -p docketd --lib pageread::tests::real_ -- --ignored --test-threads=1`
  with `DOCKET_TEST_OBSCURA`: 17 forbidden addresses/schemes refused in under 0.5 s with no process started; fixture page whose script
  fetches 203.0.113.9 reports "net blocked" (no network in fixture mode); inside the production bwrap line `/home`, a host `/tmp` canary
  are invisible, `/etc` is read-only, only `lo` exists (checked via /proc/net/dev; /sys shows host interfaces and is not evidence), env is
  clean; a page that spins forever is stopped by timeout (4.7 s), by cancel, and by dropping the future, each leaving no process within
  ~20 ms. Arguments contain no identity/storage/proxy/stealth/private-network option (non-ignored test).
- Turn level (`tests/pageread.rs`, 4 tests, stand-in reader program in the real sandbox, scripted model): off by default and reader
  missing -> explicit read-only fall back note; hostile page text is quoted as the page's words with one generation and no action;
  planner-chosen or metadata/loopback/file addresses are denied; a cancelled turn kills the sandboxed reader.
- NOT TESTED: a public page (no network use authorised), real-binary turn through the kernel (production code refuses loopback, so a
  local fixture cannot go through the turn path), DNS-rebinding between the kernel check and Obscura's own lookup (documented in
  `pageread.rs`, covered only by Obscura's guard).
- Finding while testing: process cleanup checks by a generic command-line pattern are unsafe on a shared machine; the tests use a
  per-test hard link of the binary so the pattern is unique.

## Test counts at the end
docket-proto 38; docketd lib 109 (+7 ignored: 5 real-binary/network, 2 earlier); api 74; computer 7; kernel 137; pageread 4;
computer-control 63 + 2; voice runtime 61; desktop `npm test` 6.
