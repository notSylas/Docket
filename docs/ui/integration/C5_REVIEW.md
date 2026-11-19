# C5 — Production Library and truthful onboarding

Status: final acceptance review completed; local commit/integration authorized by the user. **No push. C6 has not begun.**

## Baseline and preservation

- Reused `Local_Agent/.worktrees/ui-integration`, branch `codex/ui-integration`, HEAD `2211fd340449eefe4cd65f478c2206ddce4d7ae1`. No tracked changes existed before C5.
- Local `rust-app` remains `cc835fd668ebd9979dc9090c41010d0db602cded`. Its tree is identical to the C4 source commit, so no synchronization merge or branch switch was needed. C4 and the repository restructuring are present.
- Read the approved [integration plan](../prototype/INTEGRATION_PLAN.md), including C5 and the ownership/regression requirements; reviewed the original prototype's Library list/detail, filter, onboarding and source-setup code. The approved palettes and theme tokens are unchanged.
- `Local_Agent-rust` was on independent `e-a1-retrieval-ladder` at `4b2ec118dd358d83689cc6717185c225092ccc15` when C5 began. Its owner advanced it to `88301044b8cb9d66bbd33d7ab063c065ac44455e` during this pass (E-A2 experiment/results/pilot generator). The intervening commit changes no `app/` or `docs/api/` files. No files or branch there were changed by C5.
- Rehashed all **101 original review files** and **680 files in the approved prototype checkout**, including its untracked assets: zero differences. Earlier tracked C0–C4 documentation and screenshots are also unchanged. [Preservation record](c5/preservation.json).

## Application changes

| File | Change |
| --- | --- |
| `app/docket-app/src/ui/library.rs` (new) | Production source browser, independent detail selection, case-insensitive name filter, R2a readiness/accounting presentation, explicit scope actions, unavailable states and passive onboarding. Desktop uses separate scrolling list/detail columns; compact/short windows use one scrolling region. |
| `app/docket-app/src/ui.rs` | Register and retain Library view state; replace the legacy drawing function; require available worker as well as fresh confirmed-empty snapshot for onboarding. Label stale readiness as last-reported in selected details. Bound the existing status scroll to its allocated panel height keeping long stale statuses within the existing scrolling panel. |
| `app/docket-app/src/model.rs` | Remove two unused legacy source-label/readiness helpers and their unused import. R2a `source_view` now supplies both old- and new-daemon source presentation. R1 task/cancellation reducers are unchanged. |
| `app/docket-app/src/ui/library_tests.rs` (new) | Six regression tests covering positive empty versus unknown/error/worker-down/stale, source disappearance, browse/filter independence, next scope during an active question, stale/inactive rows, modern readiness, unsupported actions, navigation and Inspector continuity. |

Other changes are this report and `c5/` review evidence. No production fixture/demo module, backend transport edit, new API, Python engine edit, daemon/protocol edit, schema/migration, dependency, theme-token change or source lifecycle action.

## Behavior and boundaries

- Source display names, lifecycle, readiness, counts, anomalies, historical counts and accounting explanations come from `SourcesState` and R2a `source_view`; no progress percentages, fabricated metadata, zero-filled missing counts or readiness rules were added.
- Selecting a source row **only browses its details**. `Use for next question` explicitly changes the next scope. `Ask about this source` chooses that scope and navigates/focuses the composer; it does not submit a question. `All sources` is an explicit scope change. Inactive source actions are disabled; unknown/indexing/partial readiness is not a new global Ask veto.
- Disappeared scope IDs remain retained and unavailable. Reappearance still requires explicit reselection. Missing browser selection displays unavailable details; filters do not alter scope. Submitted scope and next-draft scope remain separate.
- Refresh failures retain last-good rows and original receipt age. Old rows and selected details say **Last reported**; freshness/error text remains visible. Counts and unlike accounting units are not recombined.
- Onboarding requires a successful, fresh empty source list under `SourcesState`, an available service under `StatusModel`, and the existing observed worker-up fact. Unknown/loading, worker unavailable, unreachable service, failed refresh and stale empty snapshots never become onboarding.
- Setup is passive, accurate CLI guidance. There is no Add folder, ingest, reindex, remove, reconnect, percentage progress or sample-library button, because no desktop writer API exists. Refresh is the supported action.
- No render-, filter-, theme- or navigation-triggered requests were introduced. Existing two-second status polling, ten-second idle source refresh, task admission, Stop behavior and evidence authorization are unchanged.
- Library navigation follows the existing C4 policy: close/invalidate the Inspector, retain messages/draft/scope, return to the conversation; citation activation reopens it. It does not preserve an unauthorized in-flight result or silently restore an overlay.

## Verification

Final commands ran in `app/`, offline with bounded build jobs and `/tmp/docket-c0-target`:

| Check | Result |
| --- | --- |
| `cargo fmt --all --check` | Passed — [log](c5/fmt.log) |
| `cargo clippy --workspace --all-targets --offline -- -D warnings` | Passed — [log](c5/clippy.log) |
| `cargo test --workspace --offline -- --test-threads=1` | **199 passed**, zero failed/ignored: desktop 86, protocol 30, daemon unit 25, daemon integration 58 — [log](c5/tests.log) |
| `cargo build --workspace --offline` | Passed — [log](c5/build.log) |
| Preservation and scope | Only the four listed application files changed; no protected file changes — [record](c5/preservation.json) |

All existing C2, C3, C4 and R2a semantic tests remain. The complete daemon suite covers R1 cancel/result races, restart/deadline/shutdown, evidence authorization and old-worker behavior. The existing UI test that listens for unintended backend connections still passes for navigation/theme rendering.

One initial new test looked for below-the-fold setup text at 800×600; it was corrected to inspect the full desktop view. Native automation also required settled X11 focus and correct scrolling/click coordinates; an initial scope-change attempt did not activate the intended control. A subsequent run verified the real active-scope transition and transport parameters. No production behavior was changed to satisfy those automation assumptions.

## Native transport and screenshots

Actual `docket-app` and `docketd` binaries ran on X11 with `LIBGL_ALWAYS_SOFTWARE=1` / llvmpipe, a private temporary socket and scratch directory `/tmp/docket-c5-native`. The Python process was a **synthetic fake worker**, copied from the existing test fixture with temporary source responses and request recording. No real library, ingestion, inference model, GPU evaluation or database was opened.

Native checks:

1. Ready, indexing, partial/anomalous, unknown and disconnected source fixtures display the actual R2a labels/counts. Browsing and explicit selection work in both themes.
2. Select Contracts, remove it from the next successful source response, refresh: the selected scope remains unavailable; nothing silently switches to All sources. Fail a later refresh: prior rows and age remain.
3. Explicitly choose All sources, return an empty list successfully: calm onboarding. Scroll through the setup explanation at 640×420. No writer or sample action appears.
4. Start synthetic `hang` with Contracts (`s1`), type next draft `draft`, navigate to Library, choose Research (`s2`) while the task remains active, return: submitted scope still Contracts, composer scope Research. Stop cancels the task and preserves the draft. Submitting it uses `s2` in the real JSON-RPC transport. [Recorded check](c5/scope-transport-check.json).
5. Library/Assistant navigation retains the conversation. Keyboard activation reopens C4's cached-only Inspector after service loss, accurately stating that current access has not been rechecked. Authorized-read coverage remains in the unchanged C4 transport/daemon tests; this C5 native fixture's normal answer has no evidence grant and is not claimed to prove a fresh authorized read.
6. Stop only the owned review daemon: the Library retains old rows, reports service unavailability and does not show onboarding. Long status labels remain bounded and scrollable.

[Native manifest](c5/native-manifest.json), [synthetic request records](c5/requests.jsonl), [daemon log](c5/daemon.log), [temporary worker fixture](c5/worker.fixture.txt).

| State | Native screenshots |
| --- | --- |
| Library with details | [Obsidian 1440×900](c5/screenshots/library-dark-selected.png), [Porcelain 1440×900](c5/screenshots/library-light-selected.png) |
| Responsive Library | [Porcelain 800×600](c5/screenshots/library-light-800.png), [Obsidian 640×420](c5/screenshots/library-dark-640.png) |
| Narrow scope actions after scrolling | [Obsidian](c5/screenshots/library-dark-640-detail-actions.png), [Porcelain](c5/screenshots/library-light-640-detail-actions.png) |
| Deleted selection / failed refresh | [Unavailable selection](c5/screenshots/missing-selected-source.png), [retained old rows](c5/screenshots/failed-refresh-retained.png) |
| Confirmed empty | [Obsidian](c5/screenshots/onboarding-dark.png), [Porcelain](c5/screenshots/onboarding-light.png), [640×420](c5/screenshots/onboarding-light-640.png), [setup after scrolling](c5/screenshots/onboarding-light-640-scrolled.png) |
| Active and next scopes | [Active submitted versus editable scope](c5/screenshots/active-submitted-vs-next-scope.png), [cancelled draft](c5/screenshots/cancelled-draft-retained.png), [next scoped answer](c5/screenshots/next-question-scoped.png) |
| Inspector continuity | [Cached-only Inspector](c5/screenshots/evidence-cached-continuity.png) |
| Service unavailable | [Retained Library](c5/screenshots/service-unavailable-retained.png), [640×420](c5/screenshots/service-unavailable-640.png) |

Native captures document C5 behavior; they do not constitute C6 acceptance. Captures of the final stale-details wording and cleanup are recorded in the manifest.

## Limitations and C6 dependencies

- Source setup remains CLI-only. No desktop writer endpoint exists, so no setup button executes an operation. There is no document/file browser or per-source ingest control.
- A retained source can only be judged against the latest returned snapshot. Selection is not an authorization grant; the backend remains authoritative when answering/reading evidence.
- At minimum sizes, the Library header/details scroll together. Scope actions may require scrolling; compact navigation remains outside that scroll region. Long status details also use their own bounded scroll/menu disclosures. Long stale labels can be partially clipped in the status strip, especially alongside the Inspector; reviewing their scroll/focus behavior across all views remains a C6 visual-acceptance item. No health facts or gates were removed.
- Browser selection, filter, theme and conversation remain window-local; restarting the desktop does not restore them.
- Native coverage is X11/software GL, not Wayland, IME, screen reader, multiple monitors or high text scaling. Full cross-view keyboard/focus, long-content/scale and integrated visual acceptance belong to C6 after approval.
- No backend contract change is required for C6's existing-feature acceptance. Source creation/management would require separately authorized writer APIs and is outside C5/C6.

**Implementation stopped after C5 for review. The user subsequently authorized the final verification and local integration below; C6 remains deferred.**

## Final acceptance and local integration

The focused final review found no unresolved source-scope, onboarding, stale-data or evidence-authorization correctness defect. Source browsing/filtering remains local presentation over R2a state. Failed refresh keeps last-good rows with historical labels; only fresh, positively observed empty state with available service/worker permits onboarding. Explicit next-scope changes do not modify submitted scope. C4 transport/Inspector, R1 reducers and C3 composer behavior remain covered by the unchanged regression suites. No production source change was needed during final review.

The worktree graph was checked before integration: `rust-app` remains at `cc835fd668ebd9979dc9090c41010d0db602cded` and is not checked out elsewhere. `Local_Agent-rust` is independently on `e-a1-retrieval-ladder` (observed `52547086e92f430e69853872aafc0ae973d40230`), not the integration target. It is left untouched. Local integration uses the existing UI worktree temporarily on `rust-app` and returns it to `codex/ui-integration` after verification. No new worktree, forced branch movement, stash, reset or rebase is used.

All 101 original review files and 680 prototype files were rehashed without differences; C5 untracked paths have no collisions with the current target tree. Only the four listed desktop source/test files and C5 review evidence are intended for the commit. Final acceptance command output is retained in `c5/acceptance-*.log`; final commit/merge SHAs and post-merge checks are reported after the operation completes.

The existing long stale-status-label clipping/scrolling limitation remains disclosed above for C6 visual acceptance. It is not treated as complete accessibility or cross-view visual acceptance. No backend contract change is required.
