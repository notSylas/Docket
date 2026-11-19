# C4 — Authorized Evidence Inspector

Status: final focused review completed, 2026-11-19; local commit/integration authorized by the user. **Stopped after C4. C5/C6 have not begun.** Existing UI worktree reused. No push, new worktree, dependency change or backend authorization change.

## Synchronization

- Before synchronization: branch `codex/ui-integration`, HEAD `5f2de60b28617114ad4c75f8e74020529be39f4d`, no tracked changes, 101 untracked C0–C3 review files under `docs/ui-prototype/`.
- Authoritative local `rust-app`: `5be01a640ca574a8c2d3e6de7a4166a524b062fe`, initially clean.
- Compared every untracked path against the target tree, including file/directory prefix collisions: **zero conflicts**. The restructuring tracks review evidence under `docs/ui/integration/`, a different path. Originals remain in place; nothing was moved, stashed or overwritten.
- `git merge --ff-only rust-app` succeeded. UI HEAD is now `5be01a6`; no merge commit was created. No rebase/reset was used.
- Current workspace: `app/{docket-app,docket-proto,docketd}`; protocol crate already provides `evidence::{EvidenceRequest, EvidenceResponse, EvidenceOk, Passage}`. Contract moved from `Docs/R2b-evidence-api-contract.md` to [docs/api/evidence-api-contract.md](../../api/evidence-api-contract.md).
- Read the relocated contract and approved [integration plan](../prototype/INTEGRATION_PLAN.md). The new authorized API supersedes the plan's earlier cached-only backend limitation; the visual direction and desktop ownership boundaries remain.
- Synchronized baseline: fmt and Clippy passed; **179 tests passed** (desktop 66, protocol 30, daemon unit 25, daemon API 58). [Baseline logs](c4/baseline-tests.log), [fmt](c4/baseline-fmt.log), [Clippy](c4/baseline-clippy.log).
- Final comparison confirms all 101 original untracked files are byte-identical. The authoritative checkout later acquired an unrelated untracked research assessment; it was not read or changed. [Synchronization record](c4/synchronization.json), [preservation checks](c4/preservation.txt), [original-file hashes](c4/untracked-before.json).

## Files changed

All application changes are within `app/docket-app/src/`:

| File | Purpose |
| --- | --- |
| `main.rs` | Register the desktop evidence module. |
| `backend.rs` | Internal evidence-result events, one background reader, explicit status recheck after capability/service failures. Existing ask/cancel transports and polling remain. |
| New `evidence.rs` | Bounded HTTP reads, typed local failures, serial request processing, generation invalidation and bounded busy retries; transport tests. |
| `ui.rs` | Retain completed answer task IDs, observe `evidence.v1`, bind citations to the Inspector, invalidate on navigation/new question/capability loss, responsive side/context layouts. Remove the old inline Passage ID display. |
| New `ui/inspector.rs` | Passage/context display, cached-excerpt fallback, outcome explanations, explicit retry/refresh, Close/Escape and focus return. |
| `shell.rs` | Citation action labels distinguish live inspection from cached-only viewing. Existing palette/theme/navigation behavior remains. |
| `ui/assistant_tests.rs` | Adapt the previous inline-excerpt test to the contextual Inspector; ensure copied sources retain citation labels without appending internal chunk IDs. |
| New `ui/inspector_tests.rs` | Authorization association, response invalidation, metadata/privacy, outcomes, responsive continuity and idempotent activation tests. |

`model.rs`, R1 `Pending`/`task_step`, `status_view.rs` and its tests are unchanged. Python, daemon, protocol/client crate, graph/database schemas, manifests and lockfile are unchanged. No production fixtures, demo imports, direct database access or document-file reads were added. This report and `c4/` contain review evidence only.

## Implemented behavior

**Task-bound reads.** A successful accepted answer retains its own completed task ID, independent of the current pending task, next draft and Library selection. A discarded result creates no association. Legacy results without a task ID remain cached-only. The desktop sends only `{task_id, chunk_id, before: 1, after: 1}` to `POST /v1/evidence/get`; source/version IDs are never used to widen a request.

**Capability handling.** Every status observation updates `evidence.v1` availability. Without it, citation actions say “Cached excerpt” and make no evidence call. `unsupported` and `worker_unavailable` trigger a fresh status check. Capability loss invalidates an outstanding read and stops presenting an earlier successful response as a fresh read. Typed failure explanations remain available. Capability return alone does not start a request; the user can refresh/reopen.

**Bounded, responsive transport.** One reader thread serializes evidence requests. Initial `busy` can retry three times, with 300 ms between attempts, then requires a manual action. Timeout/worker/service failures do not loop automatically. Responses are bounded to 128 KiB; passage/context sizes and same-source/version neighbour consistency are checked before display. An unknown or malformed response never supplies current text.

**Obsolete requests.** Each selection/refresh has a generation. Switching citation, closing, navigation, submitting a new question or capability loss invalidates prior work. Queued selections collapse to the latest. Both the reader and UI reject obsolete replies, including already-queued events. A read already in a blocking socket operation is invalidated rather than forcibly interrupted; its timeout is four seconds, and replacement work waits without blocking the UI or running reads in parallel.

**Presentation.** Above 1220 logical points the Inspector is a resizable right panel, bounded to 340–480 points. Below that it is a contextual central view with a persistent Close control; the conversation, draft, scope and scroll state stay in memory. Close/Escape returns to the originating citation when still available, otherwise the composer. Active responses retain Stop access in the Inspector as well as the global shortcut. Repeated citation activation is idempotent: only explicit Close/Escape/navigation closes it.

**Evidence facts only.** Render the returned passage, source display name, heading, location and recorded page fields as selectable plain text. Highlight the selected passage; disclose up to one preceding/following chunk from the same authorized version. Show preview/replacement/shortening notices only when supplied. Missing metadata is omitted. No raw chunk/source/version/task IDs, file paths, generated descriptions or guessed page numbers are Inspector fields. Response `notice` is never displayed.

**Current versus cached.** A successful read says “Stored passage · read on inspection, not continuously rechecked.” The cached answer-time excerpt is separately labelled and collapsed on success. Failure/fallback shows the cached excerpt with an explicit current-access disclaimer. `excerpt_matches_current_text` is labelled **textual consistency**, followed by a statement that it does not establish claim support. There is no “verified” badge or semantic correctness claim. All passage/heading/location content is untrusted document text; no HTML/Markdown execution, link activation or instruction interpretation is introduced.

**Typed outcomes.** `not_cited`, `not_found`, `source_unavailable`, `superseded`, `unsupported`, `busy`, `timeout`, `worker_unavailable` and unknown responses have separate safe explanations. No current passage is shown for them. Re-asking/reconnecting guidance is instructional only; it performs no lifecycle write. “Try again” is offered only for transient failures and while capability is available.

## Verification

Final commands ran offline from `app/`, with two build jobs and `/tmp/docket-c0-target` artifacts:

| Check | Result |
| --- | --- |
| `cargo fmt --all --check` | Passed — [log](c4/fmt.log) |
| `cargo clippy --workspace --all-targets --offline -- -D warnings` | Passed — [log](c4/clippy.log) |
| `cargo test --workspace --offline -- --test-threads=1` | **193 passed**, zero failed/ignored: desktop 80, protocol 30, daemon unit 25, daemon API 58 — [log](c4/tests.log) |
| `cargo build --workspace --offline` | Passed — [log](c4/build.log) |

Fourteen new tests cover exact request fields; busy recovery/exhaustion and retry spacing; serialized switching; invalidation after close; oversized/malformed/cross-version responses; all typed outcomes; completed-task association and legacy/discarded results; stale UI replies after switching/close/capability loss; internal-ID suppression, untrusted text and recorded metadata; omitted page fields; narrow close/navigation/theme continuity; and idempotent activation without duplicate reads. Existing cancellation, source-selection protection, editable-draft, task-specific Stop failure, health/readiness, hostile diagnostics, old protocol and daemon authorization tests remain green.

The first sandboxed test attempt encountered the existing Unix-listener restriction; the final suite ran with local-socket permission. Intermediate test/fixture/layout issues were corrected before final checks. Native testing caught repeated activation toggling the new pane closed; the idempotent selection/focus fix is included and regression-tested.

## Native integration: real daemon and Python evidence reader

Used actual X11 windows, software GL (`llvmpipe`) and only `/tmp/docket-c4-native` scratch data. No GPU inference, personal documents, real library, ingestion or KAG operation was used.

**Real:** Rust desktop and daemon; daemon grants/routes/priorities/soft deadline/supervision; Python `build_methods`/`serve`; `EvidenceReader`, `EvidenceResolver`, SQLAlchemy/SQLite evidence; `QueryService._citation_grants` against the scratch version boundary.

**Stand-ins:** answer retrieval/generation and health responses. The fixture composes a synthetic answer with actual resolved citations, rather than running `QueryService.ask`, semantic citation validation, vector retrieval or a model. Its synthetic health document avoids Ollama probes. Scratch rows were constructed with the existing unit-test library builder (one source, one READY version, three passages with heading/page metadata); lifecycle/text cases edited scratch rows directly and restored them. This verifies evidence transport/authorization and display, not full ingestion, semantic accuracy, real model health or lifecycle purge behavior.

| Native check | Evidence |
| --- | --- |
| Authorized completed-task read; actual heading/page; same-version neighbours | [API results](c4/scratch-api-checks.json), [real-worker log](c4/native-real-worker.log) |
| Uncited chunk rejected without revealing existence | API result `not_cited` |
| Revoked source / superseded version | Real reader returned `source_unavailable` / `superseded` |
| Changed scratch text | `excerpt_matches_current_text: false`; restored afterward |
| Soft evidence timeout | Review-only 500 ms deadline; read timed out without a worker restart; subsequent read succeeded |
| Busy plus worker recovery | Real slow Ask caused `busy`; R1 cancellation relaunched the worker; old completed-task grant still read successfully afterward |
| Daemon restart | Same retained desktop answer/task returned `not_cited` after daemon replacement; no access carried across boots — [check](c4/scratch-restart-check.json), [log](c4/native-daemon-restart.log) |
| Old worker | Existing old-worker fixture advertised no evidence capability. Cached-only Inspector; **zero** `/v1/evidence/get` calls — [check](c4/scratch-old-worker-check.json), [log](c4/native-old-worker.log) |
| Citation switch | Second citation displayed its own recorded “3. Disputes” passage/page, not the prior payment passage |

Busy retry counts and stale-response races were tested deterministically through temporary HTTP-over-Unix fixtures as well as the real-daemon busy outcome above. They are not presented as manually reproduced timing races on the Python worker.

[Native manifest](c4/native-manifest.json) records real/stubbed components and review overrides. [Scratch worker harness](c4/scratch-worker.fixture.txt), [API check harness](c4/scratch-api-checks.fixture.txt) and [scratch read records](c4/scratch-reads.jsonl) are documentary fixtures, never loaded by production. Review health interval was 2 seconds; application defaults are unchanged. The worker read records intentionally contain **synthetic** technical identifiers/text for verification; product logs gained no content logging.

### Screenshots

All captures are actual native windows with synthetic evidence:

| State | Captures |
| --- | --- |
| Desktop Inspector | [Obsidian 1440×900](c4/screenshots/01-inspector-obsidian-1440.png), [Porcelain 1440×900](c4/screenshots/02-inspector-porcelain-1440.png) |
| Contextual Inspector at 800×600 | [Porcelain](c4/screenshots/03-inspector-porcelain-800.png), [Obsidian](c4/screenshots/06-inspector-obsidian-800.png) |
| Contextual Inspector at 640×420 | [Porcelain](c4/screenshots/04-inspector-porcelain-640.png), [Obsidian](c4/screenshots/05-inspector-obsidian-640.png) |
| Resized side panel | [Capture](c4/screenshots/07-inspector-resized.png) |
| Source unavailable / timeout / recovery | [Unavailable](c4/screenshots/08-source-unavailable.png), [timeout](c4/screenshots/09-soft-timeout.png), [recovery](c4/screenshots/10-recovered-read.png) |
| Different citation | [Disputes, recorded page 3](c4/screenshots/11-second-citation.png) |
| Expired grant after daemon restart | [Cached fallback](c4/screenshots/12-daemon-restart-expired-grant.png) |
| Old-worker cached-only fallback | [Obsidian](c4/screenshots/13-old-worker-cached-only.png), [Porcelain](c4/screenshots/14-old-worker-cached-light.png) |

The review app and both manually substituted test daemons were shut down. Final host checks found no owned review app/daemon/worker and no review socket.

## Known limitations and R2b contract impact

- **No required R2b contract change.** Existing task/chunk authorization, outcomes and metadata support C4. No bypass or new daemon rule was needed.
- Evidence availability is a read-time observation, not a live revocation subscription. Refresh/reopen rechecks it. A daemon restart occurring wholly between status polls cannot be detected instantly from the current status contract; the next read returns `not_cited`. Immediate boot/revocation notifications would be separate future contract work, not a correctness claim made here.
- Already-started obsolete I/O is invalidated, not actively socket-aborted; a newly selected citation can wait for that bounded read to finish. No obsolete response is displayed.
- Context is fixed at one neighbour on each side. There is no document browser, page-image/PDF renderer, arbitrary range read or source lifecycle action.
- Conversation/task associations remain window-local. Restarted desktop history is not restored; a future conversation-reset operation must clear associations with messages.
- Native verification is X11/software GL. Screen-reader, IME, Wayland and high text-scale acceptance remain unverified. Plain-text selection across separate citation widgets retains egui's existing segmented-selection limitation.
- C5/C6 remain deferred. No claim of full production-library, inference, ingestion or semantic-answer evaluation is made.

**C4 is ready for review. No final check is failing; do not proceed automatically to C5 or C6.**

## Final acceptance review

The final source review found no unresolved correctness/security defect or documentation collision. Authorization remains task-bound at the existing daemon boundary; UI requests contain only the completed task ID, cited chunk and fixed context bounds. Reader generations plus the UI loading-state check reject obsolete replies after citation/navigation/question changes. Busy performs at most four attempts (initial plus three), with background waits; cached-only text explicitly disclaims current access and semantic verification. Existing R1/R2a/C2/C3 reducers and safeguards remain covered by the workspace suite.

All 101 original untracked C0–C3 files were rehashed with zero differences. The seven approved prototype source files match the recorded C0 source manifest. Original screenshots are untouched. The recorded native captures were reviewed again, including both themes and the scrollable 640×420 contextual Inspector. No new native session or inference was necessary for this unchanged source review.

At final review the **local `rust-app` ref remains `5be01a640ca574a8c2d3e6de7a4166a524b062fe`**, while `Local_Agent-rust` is independently checked out on `e-a1-retrieval-ladder` at `4b2ec118dd358d83689cc6717185c225092ccc15`, with untracked E-A2 work. These are distinct branches; the E-A1/E-A2 work is not part of this integration. `rust-app` is not checked out in any worktree. The authorized local merge and post-merge verification will therefore use the existing UI worktree temporarily on `rust-app`, returning it to `codex/ui-integration` afterward. No checkout, files or branch in the active experimental worktree will be changed.

Final formatting, Clippy and workspace results are recorded in the accompanying `c4/final-*.log` files. Merge/commit SHAs and post-merge results are reported separately after the local operation completes.
