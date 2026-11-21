# C6 — Final native desktop acceptance

**Verdict: CONDITIONAL for a Linux/X11 developer preview.** Tested desktop workflows pass, including native daemon startup/recovery, scope safety, cancellation, evidence transport and both approved themes. The final suite passes **202 tests**. Screen-reader support is absent in the current build; Wayland and broader IME/platform coverage remain unverified. This is not an unrestricted cross-platform release approval or a full retrieval/model evaluation.

Completed 2026-11-21 (Asia/Kolkata). No commit, merge, push, new worktree, dependency change, backend integration, or new product feature was performed. Stop after C6 for review.

## Workspace and preservation

- Existing worktree: `Local_Agent/.worktrees/ui-integration`, owned by UID 1000, current execution UID 1000. Branch remains `codex/ui-integration`; HEAD remains `44ce287bffd41ae8e1fbf90cfe0fa34afb2a8295` (C5).
- `rust-app` was inspected by ref only at `c7bd5a31b0d1e06922d81f9d74daef57842f478f`. The UI HEAD is its merge base, zero commits ahead / nine behind. The reported C5 integration `00163f648c862591b936206a44b0e2331180ce07` is in that ancestry. **The committed `app/` trees at UI HEAD and authoritative rust-app are identical.** No synchronization was necessary; the nine commits include C4/C5 integration merges and independent backend routing work.
- Read the approved [integration plan](../prototype/INTEGRATION_PLAN.md), [C4 report](C4_REVIEW.md), and [C5 report](C5_REVIEW.md). C4's already-integrated authorized evidence contract supersedes the plan's original cached-only limitation.
- At entry, `ui.rs` already contained the uncommitted C6 status fix; `ui/acceptance_tests.rs` and `ui/fixtures/status-c6.json` were untracked, as were the original C0–C3 review artifacts. Preserved original C6 bytes in [preexisting/](c6/preexisting/). The production patch was retained; acceptance tests were formatted, expanded to both themes, and adjusted to clear texture deltas before assertions so an expected failure reports cleanly.
- Tracked production diff remains confined to `app/docket-app/src/ui.rs`. New application files are test-only acceptance tests and a status fixture. No Python backend, desktop transport/backend module, daemon, protocol, schema, retrieval, evaluation, manifest or lockfile changes.
- [Before hashes](c6/preservation-before.json) and [after verification](c6/preservation-after.json): **858 original review/prototype files checked, zero final differences**. Early shared-desktop automation briefly inserted `app` into the prototype plan before per-action focus assertions were added. Restored only that exact insertion after proving the preserved original SHA-256 matched the unchanged tracked plan copy. No unrelated changes were reset or cleaned. Two misfocused captures were discarded; review captures show Docket.
- [Workspace/runtime record](c6/workspace-runtime.json). Main and backend worktrees were not reset, cleaned, checked out, merged or edited. Apart from repairing the proven automation insertion above, all file writes were in this UI worktree or `/tmp`.

## Actual environments

| Item | Observed/tested |
| --- | --- |
| OS/kernel | Ubuntu 24.04.5 LTS; Linux 6.8.0-146-generic x86_64 |
| Toolchain | rustc 1.98.1 (`48a229cea`, 2026-09-01); cargo 1.98.1 (`797e8a9bc`, 2026-08-05); Python 3.12.3 |
| Desktop | Existing GNOME X11 session, `DISPLAY=:0`; 4480×1440 combined desktop |
| Rendering | eframe/glow; launched with `LIBGL_ALWAYS_SOFTWARE=1`, `GALLIUM_DRIVER=llvmpipe`; no driver or global OS changes |
| Sizes | Actual X11 client dimensions 2560×1440, 1920×1080, 1440×900 and 640×420; headless geometry also 800×600 |
| Themes | Obsidian & Silver; Porcelain & Ink, native Library and Inspector in both themes at 1440p, 1080p and narrow sizes |
| Native services | Built Rust `docket-app` and `docketd`; private `/tmp/docket-c6-native/s`; synthetic JSON-RPC Python worker |
| Data/model | Synthetic sources/passages only; no personal library, ingestion, GPU evaluation, Ollama model or backend retrieval run |
| Wayland | No `WAYLAND_DISPLAY` or accessible Wayland socket; not tested |
| Input | Physical-key events on X11; existing IBus simple engine, Unicode composition of `é` and submission verified |
| Screen reader | eframe configured with `default-features=false`, no `accesskit` feature; no supported native AT-SPI bridge in this build. Orca speech/traversal not accepted |

Early geometry captures were invalid because the window manager retained fullscreen state. The [review harness](c6/native_x11.py) now restores only its recorded app window, asserts owned-process input focus, and checks dimensions through `xwininfo` before capturing. [Geometry records](c6/geometry.jsonl) include capture names, actual sizes and origins. Intermediate coordinate attempts that missed a row are not counted as successful interactions; final scope assertions come from the worker request records.

## User journey verification matrix

“Native” means the built desktop through the real Rust daemon and synthetic worker. “Automated” means current workspace tests; it does not imply that every race was timed manually in a native window.

| Journey | Verification/result | Evidence |
| --- | --- | --- |
| First run, daemon absent | Native: unavailable service, Ask disabled; no false empty library. Later daemon start recovered without restarting app | [Unavailable](c6/screenshots/startup-unavailable-dark.png), [recovery](c6/screenshots/recovered-dark.png) |
| First-run daemon ownership | Native: app automatically launched its daemon with the scratch worker; native window close removed daemon and socket | [Startup](c6/screenshots/automatic-daemon-startup.png), [close record](c6/automatic-startup-cleanup.json) |
| Daemon up / worker missing | Native: connected service + down worker; unknown Library explicitly says no snapshot, no onboarding | [Unknown Library](c6/screenshots/startup-worker-unavailable-unknown-library.png), [daemon log](c6/daemon-missing-worker.log) |
| Worker recovery | Native: replace only scratch daemon with a working worker; source rows return | [Recovered Library](c6/screenshots/worker-recovered-library.png) |
| Positively empty library | Native: successful empty response after explicit All sources selection; onboarding in both themes; narrow content scrolls | [Dark](c6/screenshots/confirmed-empty-dark.png), [light](c6/screenshots/confirmed-empty-light.png), [narrow](c6/screenshots/confirmed-empty-light-narrow.png) |
| Browse/filter/readiness | Native: five source fixtures; ready, indexing, partial/anomalous, unknown and disconnected. Filter Research; inspect selected details without submitting | [Filter](c6/screenshots/library-filter-keyboard.png), [details](c6/screenshots/library-light-selected.png) |
| Document browsing boundary | Current Library browses **sources**, not individual files/pages. No document-list endpoint or full document browser exists; C6 adds none | Existing C4/C5 contract; limitation below |
| Explicit next scope during active Ask | Native: `hang` sent with `s1`; Research selected for next draft while submitted scope retained; cancel then submit draft sends `s2` | [Active/next scopes](c6/screenshots/active-vs-next-scope.png), [transport assertions](c6/scope-unicode-transport.json), [requests](c6/requests.jsonl) |
| Vanished source selection | Native: remove selected `s2` from successful refresh; unavailable selection retained; no widening to All | [Unavailable selection](c6/screenshots/vanished-scope-retained.png); automated C2 guards cover attempted submission |
| Failed refresh / recovery | Native: retain last-good rows and age, show failure; restore fixture and refresh successfully | [Failed refresh](c6/screenshots/failed-refresh-retains-rows.png), request log |
| Library/Assistant continuity | Native navigation retains question, scope and answer; automated C5 also covers filter/detail/navigation and Inspector continuity | Scope captures and `ui::library_tests` |
| Multiline question / Ctrl+Enter | Native: question contains newline; plain Enter edits, Ctrl+Enter submits from composer | [Multiline](c6/screenshots/multiline-answer-light.png), exact JSON-RPC question in requests |
| Cancellation / late response | Native `late`: worker emitted late marker after SIGTERM; terminal Stopped shown, no late answer; next draft retained | [Stopped/draft](c6/screenshots/late-cancelled-next-draft.png), [late marker](c6/late-marker), task/daemon log; R1/C3 race tests |
| Ask failures / successive questions | Native `rpcerr` produces failure, later `hang` cancel and scoped next question succeed | [Failure](c6/screenshots/ask-failed-recoverable.png), [successive scoped answer](c6/screenshots/successive-scoped-answer.png) |
| Cancel failure / Stop-result order | Automated: early/repeated Stop, StopFailed retry and legitimate-result path, stale task cancel failure, accepted result not retroactively cancelled | Existing model, C3 UI and daemon task tests; final suite |
| Citation and authorized read | Native answer grants produce `/v1/evidence/get` calls and stored-passage UI with read-time disclosure | [Inspector](c6/screenshots/inspector-light-1080p.png), [daemon log](c6/daemon-ready.log), [worker evidence calls](c6/evcalls) |
| Neighbouring passages | Native expands bounded same-version before context; API smoke validates one neighbour each side. After disclosure uses same existing UI code | [Neighbour](c6/screenshots/neighbors-expanded.png), [API results](c6/api-smoke.json) |
| Selection during read | Native select slow first citation then second; final Inspector contains `c2`, not prior text. Deterministic serialization/generation tests prove obsolete-reply rejection | [Second selection](c6/screenshots/citation-switch-current-c2.png), transport/Inspector tests |
| Worker busy and recovery | Native reader exhausts bounded busy retries and offers explicit retry; cancel scratch blocking task and reopen successfully | [Busy](c6/screenshots/inspector-worker-busy.png), [recovered](c6/screenshots/inspector-busy-recovered.png), API smoke |
| Evidence worker unavailable / timeout | Automated typed outcomes, capability invalidation and soft-timeout recovery; native old-worker fallback tested. No separately timed native `worker_unavailable` evidence response claimed | Current evidence, Inspector and daemon tests |
| Cached-only evidence | Native old-capability worker: action says Cached excerpt, current passage unavailable and current access explicitly not rechecked, in both themes | [Dark](c6/screenshots/cached-only-old-worker-dark.png), [light](c6/screenshots/cached-only-old-worker-light.png); old-worker daemon has zero evidence routes called |
| Untrusted document text | Native stored text contains HTML, file-link syntax and imperative text; rendered literally inside untrusted passage area, no link action or verification badge. Hostile `notice` ignored | Inspector captures, worker fixture; existing hostile-metadata tests |
| Service loss with retained history | Native keeps conversation and shows last-known operational facts as old; Ask disabled; no onboarding | [Narrow service loss](c6/screenshots/service-lost-assistant.png) |
| Keyboard/modal/focus | Native Ctrl+1/2, Ctrl+K search/Enter, theme shortcut, Stop shortcut, Escape Inspector and Tab focus; automated palette arrow/Enter, modal submission guard and focus return | Acceptance/C3/C4 tests; [keyboard capture](c6/screenshots/keyboard-focus.png). Exhaustive AT traversal remains open |
| IME | Native IBus Ctrl+Shift+U composition commits `é`; Enter commits composition without Ask; later Ctrl+Enter submits exact Unicode text | [Composer](c6/screenshots/ime-unicode-attempt.png), scope/Unicode transport assertions |

## Confirmed desktop fix and regressions

The pre-existing uncommitted C6 patch fixes the C5 stale-status strip clipping defect. On the unpatched C5 UI, the new layout regression fails at 640×420: Database text has bottom **422**, beyond clip bottom **414**. [Reproduction log](c6/baseline-layout-regression.log). Only the existing UI file and test file were temporarily replayed for this check and restored in `finally`; no branch movement occurred.

Retained production changes:

1. Compact stale chip label ends in `· old`; its menu includes the full original freshness/age text and details, available by click or keyboard rather than hover alone.
2. Bound status separators to 24 points so wrapped rows cannot stretch and place labels outside their viewport.
3. Estimate footer height from rendered chip widths, cap it to preserve central controls, and explicitly allow a scroll viewport shorter than egui's default 64 points.

The visual tokens, font system, status semantics, freshness thresholds, Ask gate, backend polling, cancellation reducer, evidence authorization and source-scope rules are unchanged. No other production fix was warranted by confirmed evidence.

Three C6 tests add to the 199-test C5 baseline: all five status controls stay painted and vertically unclipped across five sizes in **both themes**, short footer viewport stays bounded, and palette search/arrow/Enter activation preserves draft and does not submit. These were already present as uncommitted C6 work at entry; this pass preserved and completed their verification rather than claiming new authorship. [Final focused tests](c6/final-focused-tests.log).

## Automated verification

Executed from the actual Rust workspace, `Local_Agent/.worktrees/ui-integration/app`, offline, with `CARGO_BUILD_JOBS=2` and `CARGO_TARGET_DIR=/tmp/docket-c6-target`:

```sh
cargo fmt --all --check
cargo clippy --workspace --all-targets --offline -- -D warnings
cargo test --workspace --offline -- --test-threads=1
```

| Check | Final result |
| --- | --- |
| Formatting | PASS; [log](c6/final-fmt.log) |
| Clippy, workspace/all targets, warnings denied | PASS; [log](c6/final-clippy.log) |
| Desktop unit tests | **89 passed**, 0 failed/ignored; 5.22 s |
| Protocol unit tests | **30 passed**, 0 failed/ignored |
| Daemon unit tests | **25 passed**, 0 failed/ignored; 0.06 s |
| Daemon integration tests | **58 passed**, 0 failed/ignored; 54.28 s |
| Total | **202 passed**, 0 failed/ignored; binary/doc-test targets with no tests also pass; [full log](c6/final-tests.log) |
| Workspace build | PASS; [build log](c6/build.log) |
| Additional real-daemon smoke | PASS: authorized read/neighbours, uncited rejection, busy, cancellation, completed grant after worker restart; [log](c6/api-smoke.log), [results](c6/api-smoke.json), [harness](c6/api_smoke.py) |
| Diff hygiene | `git diff --check` passed |

Initial sandboxed suite: 81 desktop tests passed, eight failed because local socket listeners were denied. This environmental failure is retained in [initial log](c6/tests.log); the permitted local-socket rerun and final suite pass. The intentionally failing unpatched-C5 layout reproduction is not a final-suite failure. Native automation initially had focus/fullscreen/coordinate errors; these were corrected and affected captures replaced, rather than changing production behavior to suit automation.

R1 cancellation races, R2a freshness/status, R2b authorization, C2 scope guards, C3 composer/modal behavior, C4 Inspector semantics and C5 truthful onboarding remain covered by unchanged regression suites. No test was removed. C6 synthetic smoke does **not** re-prove Python EvidenceReader/database behavior: C4's real scratch-library evidence record remains available separately.

## Visual evidence

All linked images are native Docket captures with synthetic content. Actual dimensions were asserted for the final responsive captures.

| View | Obsidian & Silver | Porcelain & Ink |
| --- | --- | --- |
| Library 2560×1440 | [Dark](c6/screenshots/library-dark-1440p.png) | [Light](c6/screenshots/library-light-1440p.png) |
| Library 1920×1080 | [Dark](c6/screenshots/library-dark-1080p.png) | [Light](c6/screenshots/library-light-1080p.png) |
| Library 640×420 | [Dark](c6/screenshots/library-dark-narrow.png) | [Light](c6/screenshots/library-light-narrow.png) |
| Inspector 2560×1440 | [Dark](c6/screenshots/inspector-dark-1440p.png) | [Light](c6/screenshots/inspector-light-1440p.png) |
| Inspector 1920×1080 | [Dark](c6/screenshots/inspector-dark-1080p.png) | [Light](c6/screenshots/inspector-light-1080p.png) |
| Inspector 640×420 | [Dark](c6/screenshots/inspector-dark-narrow.png) | [Light](c6/screenshots/inspector-light-narrow.png) |

Long source names wrap within rows/details; composer scope truncation retains the full hover label. At 640×420, Library/Inspector content requires scrolling, while navigation, Inspector Close and operational footer remain reachable. The composer has a separate bounded draft scroll. Selection/focus indicators and failure/old-state labels use the approved theme tokens. No palette change or redesign was introduced.

## Limitations, issues and preview conditions

**Blocking correctness defects in the tested scope: none found.** Current automated checks have no failures. All owned review processes and private sockets are gone: [cleanup](c6/cleanup.json).

**Major limitations for broader release:**

- Current build lacks the native accessibility bridge. Full screen-reader use is unsupported; do not advertise accessible production readiness. Address in a separately reviewed desktop accessibility change, then run Orca/AT-SPI acceptance.
- No accessible Wayland environment was present. X11 acceptance cannot establish Wayland input, scaling, focus or graphics behavior. Windows/macOS, alternate GPUs, high-DPI scaling and cross-monitor moves were not accepted here.
- Only IBus simple Unicode composition was exercised. CJK candidate windows, complex-script preedit, reconversion and alternative engines need native verification.
- Library is a source browser, with CLI-only setup instructions. Individual document/file browsing, arbitrary passage navigation and page/PDF rendering are existing product/contract gaps; implementing them would exceed C6. If per-document browsing is mandatory for the intended preview, that requirement remains a release blocker.
- Synthetic worker answers/evidence validate integration, not retrieval quality, real-model residency, ingestion, production database revocation, packaging/install paths or M-B1. Claude's backend work was intentionally not integrated or evaluated.

**Minor usability limits:** at the minimum window size, scrolling is needed for long source details, setup guidance, neighboring passages and long disclosures. Long scope labels consume extra Library height. Theme and conversation/filter state remain window-local; theme resets on restart. Already completed evidence is a read-time observation, not continuous authorization. These behaviors are disclosed rather than presented as fresh verification.

A [reproducible manual checklist](c6/MANUAL_ACCEPTANCE.md) covers unavailable platforms and exhaustive keyboard/accessibility follow-up. Retained [launcher](c6/native_session.py), [worker fixture](c6/worker.fixture.txt), [source fixtures](c6/source-fixtures.json), [request records](c6/requests.jsonl) and native control harness support repeating the isolated synthetic scenarios. Fixture scripts are review assets, never production startup inputs.

## Recommended developer-preview steps

1. Review this desktop-only patch and acceptance evidence; keep the current branch/dirty-state boundary until separately authorized integration.
2. Offer a limited Linux/X11 preview with source browsing, CLI setup and current accessibility/platform limitations explicitly stated; use a disposable public/synthetic library for initial sessions.
3. Run the manual Wayland, richer IME, full keyboard, scaling and screen-reader gates before expanding support claims. Review accessibility enabling and labels as a focused desktop change.
4. On the separately integrated backend release candidate, repeat startup, scoped Ask, cancellation and authorized evidence journeys against a public indexed library and a real model. Keep that backend validation independent from this C6 desktop verdict.

**C6 work is complete and stopped for review. No commit, merge or push.**
