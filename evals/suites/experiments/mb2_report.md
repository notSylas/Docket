# M-B2: multi-document correctness and source identity

Branch `m-b2-source-completeness` (from `rust-app` `c7bd5a3`), backend only. No schema, Rust, protocol, UI or dependency change. `kag_scoping`, `doc_routing`, `doc_identity_routing` stay `off`.

## 1. Root cause

`extract_signals` (`intelligence/query/signals.py`) scopes a question to a file only when **exactly one** eligible file is explicitly named, and the eligible set is "READY/TEXT_READY versions of ACTIVE sources". A revoked, superseded, pending or never-ingested file is simply not in that set, so it is invisible to the matcher. A question naming one available and one unavailable file therefore looks like a question naming one file: it is scoped to the available file and answered, and nothing says the other was dropped. The same blindness meant a question naming **only** an unavailable file was answered from the whole library (flag off), or from the whole library after a discarded search (flag on, M-B1b E2).

Reproduced before the fix (fast path, flag off and on, same library as M-B1b): superseded-only, revoked (with an ACTIVE byte-identical twin), not-ready and unknown (quoted, never ingested) names next to an available file were all answered from the available file; a named file outside the selected scope next to one inside was answered from the selected scope; the agent path started the agent in every case. Flag on, a lone revoked name abstained only **after** a global search had run.

## 2. Source-completeness policy

"Explicitly named" is the existing explicitness (full file name with extension, full stem in quotes, stem next to a file noun) plus the verbatim full file name (punctuation-safe). Title or company words are never a file reference.

| # | Situation | Behaviour | Reason code |
|---|---|---|---|
| 1 | All named files available, one named | scope to it (unchanged) | n/a |
| 2 | All named files available, several named | no scoping, global hybrid inside the boundary (unchanged; see limitation L1) | n/a |
| 3 | One of several named files unavailable (revoked, superseded-only, pending/failed, removed source) | **refuse**, no search, no model call | `SOURCE_UNAVAILABLE` |
| 4 | A single named file unavailable | **refuse** (was: answered from other files), no search | `SOURCE_UNAVAILABLE` |
| 5 | Named available file plus a quoted file name no version ever carried | **refuse** | `SOURCE_UNAVAILABLE` |
| 6 | Lone quoted unknown file name | unchanged (L2) | n/a |
| 7 | Several named files, at least one outside the selected scope | **refuse**, neutral text (no folder label) | `SOURCE_UNAVAILABLE` |
| 8 | Single named file outside the selected scope | existing message and `NO_EVIDENCE` | unchanged |
| 9 | Named file also held by a current version (re-ingested file) | available; an old version never makes it unavailable | n/a |
| 10 | Byte-identical twin of an unavailable file | never a substitute; case 3/4 applies | `SOURCE_UNAVAILABLE` |
| 11 | Near-duplicate or `(1)` copy named explicitly | the named file is the identity; the other copy is not implied | n/a |
| 12 | Follow-up whose rewrite carries an unavailable file from earlier in the conversation | refuse | `SOURCE_UNAVAILABLE` |
| 13 | Agent path | same decision, taken before the agent is built into a run; the agent is never invoked | `SOURCE_UNAVAILABLE` |
| 14 | Title/company words only (no file reference) | unchanged | n/a |

Invariants: a mention can only narrow, never add a version to the scope; the refusal text is one constant that names nothing and is identical for revoked, superseded, not-ready, unknown and out-of-scope (it cannot reveal which, or whether the file exists); the decision happens before any retrieval, so no unauthorized or superseded chunk can enter candidates or context. Decision: **abstain** (existing `SOURCE_UNAVAILABLE` code and answer text). Answer-with-caveat would need a new response field (see section 5), so it is not used.

## 3. Implementation (smallest backend change)

- `intelligence/query/signals.py`: `load_ineligible_names`, `find_named_sources` (classifies explicit names as available / unavailable / unknown; longest name wins; a name carried by an eligible version is available), `NamedSources`; two defaulted fields on `QuerySignals` (`named_gap`, `named_groups`).
- `intelligence/query/service.py`: `_query_signals` classifies once per question (and rewrite) and fills the two fields; `_named_source_gap` (static, uses the signals and the selected boundary); `_abstain_source_unavailable`; one call in `_ask_fast` and one in `_ask_agent` before scope/retrieval/agent; `SOURCE_UNAVAILABLE_MESSAGE` constant reused by the M-B1 flag-on path (same text).
- Tests: new `tests/unit/test_source_completeness.py` (39 tests); `test_doc_identity_service_path.py` (xfail flipped to a passing test; two characterisations that encoded the unsafe flag-off behaviour updated, see section 4); comments in `core/config.py` and `docs/architecture/NEXT_PHASE_ARCHITECTURE.md`.

## 4. Flag-off behavioural change (intentional)

Applies to the **default configuration** (query scope is enabled by default; no routing flag involved). Re-ran `mb1b_flagoff_compare.py` on an export of `c7bd5a3` and on this branch with the flag unset: 6 of 8 records byte-identical; the 2 that differ are exactly the inputs that name an unavailable file (revoked-only, superseded-only). Before: a global search ran and a model call was made with other files' text; after: `SOURCE_UNAVAILABLE`, 0 searches, no prompt. Every other input is unchanged: same searches, scopes, prompt, answer, citations, warnings.

What now abstains that previously answered (any flag value): (a) a question explicitly naming a revoked/removed/superseded-only/pending/failed file, alone or with others; (b) a named available file plus a quoted file name unknown to the library; (c) several named available files when at least one is outside the selected scope. Old text in two M-B1/M-B1b characterisation tests asserted the previous behaviour and was rewritten; nothing else changed.

## 5. Named-unavailable contract

Existing fields carry it safely: `abstained=True`, `abstention_reason=SOURCE_UNAVAILABLE`, constant answer text, `validation_warnings=["a named file is not available"]`, empty citations. Not conveyable without a protocol/UI change (future work, not invented here): which file was unavailable and why (revoked vs superseded vs not ready), a partial-answer-with-caveat mode, and a "retry with the remaining files" action. The routing trace (`doc_layer`) is not forwarded by the worker, as found in M-B1b D3.

## 6. Agent-path verification

A recording fake agent shows `invoke` is never called for cases 3, 5, 7, 10, 12 on the agent path and is called exactly once for an all-available named question; the model is never called on a refusal. The real tool-level boundary and grant enforcement (`test_query_scope`, `test_agent_graph_tool_enforcement`, `test_citation_grants`, `test_evidence_get`) are unchanged and pass.

## 7. Verification (runner summary lines)

| Run | Before (`c7bd5a3`) | After |
|---|---|---|
| New `test_source_completeness.py` | 20 failed, 14 passed, 1 xfailed (of 35 at that stage, new file run against the old tree) | `38 passed, 1 xfailed` (39 tests incl. strict xfail L2) |
| 23 existing relevant files (routing, identity, scope, signals, query service, isolation, trust, agent enforcement/tools, citation grants, evidence, KAG lifecycle/provenance, purge/resolve/manager, worker protocol) | `504 passed, 1 xfailed` | `543 passed, 1 xfailed` (the 24-file run adds the new file and the flipped M-B1b xfail) |
| Full `tests/unit` + `tests/integration` | `2561 passed, 1 skipped, 1 xfailed` (M-B1b) | `2600 passed, 1 skipped, 1 xfailed in 466.82s` (+39 = 38 new tests + the flipped xfail; the one xfail is now L2) |

One regression was caught on the way: `test_query_run_isolation` (stubbed engine) failed when the check queried the database itself; fixed by classifying inside `_query_signals`, which also avoids a second eligibility load per question. Rust was not rebuilt: no Rust-visible file changed (`git diff c7bd5a3..HEAD --stat` touches only `backend/`, `docs/architecture/`, this report). Not run: `e2e`, `gpu`, Rust crates.

## 8. Cost

One extra SQL query per question (distinct names of ineligible versions) and a linear name scan with a cheap all-tokens-present prefilter: measured in isolation 1.6 ms (300+300 names), 26 ms (5,000+5,000), 106 ms (20,000+20,000) p50. Memory: transient name lists only. The SQL scales with library history (all superseded versions), as noted in M-B1b D6; a cached name index would be the fix if this matters at 5,000+ documents.

## 9. Limitations

- **L1** Two or more available named files are still not scoped (existing "never guess" rule), so a comparison question can be answered from one of them without saying so. A per-document coverage check on the final context is the future fix.
- **L2** A lone quoted unknown file name is still answered from the library (no record proves it was a source; broadening risks refusing legitimate quoted strings). Strict xfail documents it.
- A file never ingested and named without quotes or extension, and wording that only implies a file ("the revoked contract"), are not detected.
- Same-name current version hides an older unavailable one by design (case 9).
- Daemon-level cancellation is untested (Rust); the new check is synchronous, stateless and runs before any retrieval or background work.
- Detection depends on file names the library holds; a file renamed after revocation is not recognised.

## 10. Recommendation

Safe to integrate locally into `rust-app` (note: during this work `rust-app` advanced from `c7bd5a3` to `af1b61b`, the Codex C6 merge, which touches no `backend/`, `docs/architecture` or `evals` path; a fast-forward is no longer possible, but `git merge-tree` reports a clean merge, and the Python suite should be re-run on the merged tree) (backend-only, no contract change, full suite green): it removes a silent-partial-answer failure for the default configuration, keeps the existing abstention contract, and leaks nothing. Flag-off output is intentionally different only for the three input classes in section 4. Follow-ups (not blockers): protocol/UI for which-file/why and caveat mode, per-document coverage for multi-file comparisons (L1), name index for very large histories.
