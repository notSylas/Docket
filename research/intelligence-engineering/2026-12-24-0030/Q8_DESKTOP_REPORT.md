# Q8: Renaissance desktop closed against the production runtime

Branch `recovery/intelligence-2026-12-24`. Zero model generations (ledger still 709 lines). All data was scratch data.

## Read this first: what "verified" means here

| Kind | What it was | Where |
|---|---|---|
| Unit and headless UI tests | egui rendered without a window, real typed data | `cargo test -p docket-app` (186 tests, 11 new) |
| Real-process backend test | The app's `Backend` starts the real `docketd`, which starts a Python scratch worker; scripted model on loopback | `apps/desktop-legacy/src/backend/e2e_tests.rs` |
| Real-window run | The real `docket-app` window on a private Xvfb display, driven by its own debug script hook (`DOCKET_APP_SCRIPT`) | `apps/desktop-legacy/tools/q8_gui_smoke.py`, screenshots in `q8/` |
| Human verification | A person using the window with a mouse, keyboard and eyes | NOT DONE. See the checklist below. |

Every model reply in every test above is a scripted string. The document worker is a made-up-documents fixture
(`apps/desktop-legacy/tests/fixtures/q8_worker.py`, a copy of the daemon test worker plus a full `evidence.get` passage and `sources.list`).
Nothing here says anything about answer quality from a real model. The Xvfb window input is the app's own debug hooks (the same methods
its buttons call), not physical clicks, and debug hooks do not exist in release builds.

## What was wrong, and what changed

1. **Answer status was not shown.** The card heading was either "Insufficient evidence" (abstained) or "Library response". A `partial` answer, a
   clarification, an unsupported operation, a refusal or a stop all read as "Library response". Now `status_view::outcome_view` maps the runtime's
   closed `AnswerOutcome` to a heading, a tone and one plain sentence:
   complete = "Library response"; partial = "Partial answer"; clarification_required = "Needs clarification"; insufficient_evidence = "Insufficient evidence";
   unsupported_operation = "Not supported"; authorization_failure = "Not permitted"; cancelled = "Stopped"; infrastructure_failure = "Service problem".
   A missing status is shown with "This service did not record whether the answer is complete" (never as complete); an unknown string is "Response"
   with a note; `complete` plus abstained, unmet requirements or citation violations resolves to the less favourable reading. The kernel client now passes
   the runtime's `outcome` (or the envelope's `answer_status`) through unchanged, a `denied` turn is a "Not permitted" card instead of an error banner, stored
   turns carry their status when a conversation is reloaded, and "Copy answer with sources" is offered only for an actual answer. A refusal, failure or stop
   is no longer sent as context for the next question.
2. **Citations stopped opening after every kernel answer (real defect).** After each turn the app rebuilds the screen from the daemon's stored record. That
   cleared the per-answer task ids and closed any open source panel, so clicking a citation showed only "Cached excerpt" and an open passage vanished about
   1.5 s later. The stored turn now carries its daemon task id, the rebuilt screen restores it, and an open passage stays open when the same citation is still in
   the record. Seen fixed in the real window (`q8/A1_partial_with_source.png`: "Stored passage read, text matches excerpt", with the page and neighbouring clauses).
3. **The kernel path needed an environment switch.** The app now uses it whenever the service reports `kernel.v1` (`DOCKET_KERNEL_CLIENT=0` forces it off,
   `=1` forces it on).
4. **Settings: configurable model endpoint.** New `settings.rs` plus a "Model endpoint" card in Setup. It is saved to `~/.config/docket/app-settings.json`
   (`DOCKET_APP_SETTINGS` overrides the file). It is validated on this computer only (127.0.0.1 or localhost; anything else is refused with a sentence), the same rule the daemon
   enforces, and applied when the app starts its own service as `DOCKET_KERNEL_MODEL_ADDR`, `DOCKET_KERNEL_EMBED_ADDR` and `OLLAMA_HOST`. A service already
   running keeps its address and the card says so. Non-loopback provider endpoints are deliberately not allowed (documents are sent to the model). Other provider
   kinds are not part of this change.
5. **Lifecycle.**
   - One backend's `Drop` used to stop whichever daemon the process owned. It now stops only a daemon that backend started (this also removed a cross-test race).
   - Hard-killing the app (SIGKILL, crash, OOM) left `docketd` and the worker running forever (observed in the first GUI run). An owned daemon now gets
     `PR_SET_PDEATHSIG(SIGTERM)` (in `crates/docket-proto/src/lifecycle.rs`, additive, not for `DOCKET_SHARED_DAEMON=1`), and the daemon's own SIGTERM path stops its worker.
     The same GUI run, killed by its own timeout, left nothing running. Caveat: the signal follows the spawning thread, which is the app's main thread.

Cross-boundary changes I had to make: only `crates/docket-proto/src/lifecycle.rs` (item 5). No daemon crate was edited.

## Automated results

- `cargo test -p docket-app -p docket-proto`: 186 + 44 passed. New: 3 `settings` tests, 2 `kernel_client` tests (outcome pass-through, refusal not an error, kernel
  path decision), 6 `q8_tests` (every outcome heading and "only complete is a Library response", missing/unknown/contradicted status, partial keeps citations,
  refusal sentence once, context rules, endpoint refusal and card, rebuild keeps the citation openable), 1 real-process end-to-end test.
- Real-process end-to-end (`backend::e2e_tests`, needs `cargo build -p docketd` first; `DOCKET_REQUIRE_E2E=1` makes a missing daemon a failure): the app starts the daemon
  with the saved endpoint (the scripted model sees every call at that port); the daemon reports `kernel.v1`; complete, partial, clarification_required,
  insufficient_evidence and unsupported_operation arrive unchanged; a cited passage is read through the daemon's grant check with its neighbouring passages; an
  uncited chunk is refused; after the source changes the passage reports `superseded` and the earlier answers are revoked by the daemon; a follow-up stays in the same
  conversation; Stop on a slow model call returns `Cancelled` in well under the call's 8 s and the worker never receives the cancelled question; dropping the
  backend leaves no process whose environment names the scratch socket, and nothing answers on the socket.
- Real window (`q8_gui_smoke.py`, result in `q8/gui_smoke_result.json`): scenario A (ask, open citation, ask again, ask slow, Stop, quit) exited 0 and left no
  process or socket; scenario B (SIGTERM mid-session) exited 143 and left no process or socket. Screenshots: `q8/A1_partial_with_source.png`
  (partial heading, note, citation, evidence inspector), `A2_complete.png`, `A3_stopped.png` ("Stopped", no copy button).
- Not mine and not caused by this change: `cargo test -p docketd` has 4 `nexus::` failures (isolated-display and browser fixtures). I did not investigate them.

## Not covered by automation

Streaming here means the kernel's lifecycle phases (Accepted, Working out what was asked, Asking your documents, Retrieving passages), which the window
shows. The kernel path produces no token-by-token text, so there is no partial-text streaming to verify on that path. The older task path's text deltas keep
their existing tests. Provider kinds beyond an Ollama-compatible loopback endpoint, first-run flow on a clean profile, packaging and install (Q9), voice (Q6) are out of scope.

## Human desktop checklist (still pending, owner participation needed)

Use scratch data: `./app/docket.sh start --demo --data /tmp/docket-q8-human` (or `tooling/launch/kernel.sh up --data DIR --sample`), never your real library.

1. Window opens, Setup shows Ready, closing the window leaves no `docketd` or worker (`pgrep -af docketd`).
2. Ask a question; progress lines appear; the answer is cited; clicking a citation opens the passage in the right-hand inspector and Esc closes it.
3. Resize below 1220 px wide: the inspector becomes an overlay and is still readable and closable.
4. Ask something the documents cannot answer: heading is "Insufficient evidence", no figure is invented.
5. Press Stop during a slow answer: heading "Stopped", the input is usable again.
6. Setup, Model endpoint: type `10.0.0.5:11434` (refused with a sentence), `127.0.0.1:11434` (Saved). Restart Docket and confirm it still shows the saved value.
7. Ask a follow-up ("and the deposit?") and confirm it answers in the same conversation; reload the conversation list and confirm the old answers keep their status headings.
8. Keyboard only: Tab reaches every control, focus rings are visible in both themes.
9. Kill the window process (`kill -9`) and confirm `docketd` and the worker disappear within a few seconds.

## Commands

- Tests: `CARGO_TARGET_DIR=<dir> cargo build -p docketd --offline && cargo test -p docket-app -p docket-proto --offline`
- Real-window smoke: `python3 apps/desktop-legacy/tools/q8_gui_smoke.py --app <target>/debug/docket-app --daemon <target>/debug/docketd --xvfb <path>/Xvfb --out DIR`
  (Xvfb found at `/home/pc/Desktop/Rajdeep_Dev/Docket/services/visual-worker/vendor/usr/bin/Xvfb`)
- Launch the product (scratch data): `./app/docket.sh start --data /tmp/docket-q8-human` ; stop: `./app/docket.sh stop --data /tmp/docket-q8-human`
