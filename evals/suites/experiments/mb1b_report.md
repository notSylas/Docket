# M-B1b: production-path safety and integration verification of default-off document-identity routing

**Written for:** the Docket owner, to decide whether the default-off M-B1 code is safe to merge.
**Tree:** branch `m-b1-safe-routing` in the existing `Local_Agent-rust` worktree. Reviewed HEAD was `f364e79`; this checkpoint adds commit `9b7c424` and a report commit. Nothing pushed or merged. No schema, Rust, protocol or UI change; no Codex worktree touched; E-A/E-B/M-B1 experiment artifacts untouched. Routing remains **off by default**; Arm C and KAG-lite are untouched.

## 1. Summary

- **One real defect found and fixed (flag-on only):** a question that quotes a file that exists only as a revoked, superseded or not-yet-ready version was *not* refused: the identity resolver correctly declined to route to a copy, but the unchanged baseline search then ran over every document and the model answered from other files, including the file's byte-identical twin. Two new service-path tests failed on `f364e79` and pass now. The fix returns the existing closed abstention code `SOURCE_UNAVAILABLE` with no model call. With the flag off nothing changes.
- **Flag-off compatibility holds on the observable path:** the same 8 questions through the real service (real FTS5 + LanceDB, scratch library) produce a byte-identical record (every search call and scope, prompt, answer, citations, warnings, `doc_layer`) on `b75eb07` and on this branch with the flag unset or `off`.
- **Three documentation discrepancies** and **one remaining behavioural gap** (partially-named unavailable source) are listed in section 2; none is a flag-off regression.
- **Recommendation (section 9):** safe to merge as a default-off feature, with the conditions listed there. It is not ready to be enabled.

## 2. Reconciliation: implementation versus `mb1_report.md`

Method: `git diff b75eb07..f364e79 -- backend` (7 files, +1125/-8), the M-B1 tests, then behavioural probes through `QueryService`.

| # | Claim in `mb1_report.md` | Finding | Effect |
|---|---|---|---|
| D1 | §4: "flag off: ... the identity module is never imported on the query path" | **Inaccurate.** `layer.py` now imports `identity` at module level and `service.py` imports `layer.flag` at module level (it was imported lazily before). Probe: importing `docket.intelligence.query.service` loads `documents.layer` and `documents.identity` on this branch and neither on `b75eb07`. No identity code *runs* with the flag off (test `test_flag_off_never_touches_the_resolver...` replaces its entry points with raising stubs), so this is an import-time side effect only. | cosmetic; correct the wording |
| D2 | §3 E2 / §10: a named unavailable source "is never routed to a copy"; reported "only in the trace" | **True for the routed leg, not for the answer.** The baseline hybrid search still ran and the model answered from other documents. Proven by `test_named_revoked_source_abstains...` and `test_named_superseded_only_version_abstains` failing on `f364e79`. | **fixed here** (section 5) |
| D3 | §4: the trace is the way the user learns a decision | **The trace never leaves the engine.** The worker's `query.ask` forwards only `answer`, `abstained`, `ask_metadata` (closed codes), `citations` and `timings`; `QueryResult.doc_layer` is not forwarded. | the trace is for logs and evals only |
| D4 | `identity_route` docstring: "budget breach" falls back | There is a size guard (`MAX_ROUTER_DOCS = 20,000`) but no wall-clock budget. | document; see section 7 |
| D5 | §1/§10: "agent path not wired" | Accurate for the routed leg, but the verbatim file-name matching (`E1b`) lives in `_query_signals`, which both paths use, so with the flag on the agent path also gains punctuation-safe explicit scoping. | state it; not harmful |
| D6 | §3 "stamp ... rebuilt when the eligible set changes" | Also, each query runs `load_eligible_versions` and the E2 scan over **all ineligible versions** (`instr` over every superseded/revoked row). Cost grows with library history, not only with live documents. | scaling note, section 7 |
| D7 | config | `doc_identity_routing` is part of `documents_build_enabled`, so turning the flag on also enables document-layer building at ingestion. | by design; note in the rollout plan |

## 3. Behaviour verified through the real service path

New file `backend/tests/unit/test_doc_identity_service_path.py` (plus helper module `_doc_identity_library.py`): the real `QueryService.ask`, the real `hybrid_search` (FTS5 + LanceDB, deterministic fake embeddings), the real document layer, a scratch SQLite database built per test; only the generation model is fake. The library has 15 versions: a byte-identical pair, a near-duplicate, three same-title services agreements, same-company siblings, a punctuated file name, a revoked source with an active byte-identical twin, a superseded-only file, and a re-ingested file whose superseded predecessor stays in both indexes.

| Case requested | Test(s) | Result |
|---|---|---|
| explicit in-scope named source | `test_explicit_named_source_wins_and_is_never_inferred` (both flags; exactly one search, scope = the quoted `(1)` copy; no identity trace), `test_punctuated_exact_filename_scopes_...` | pass |
| named but revoked | `test_named_revoked_source_abstains_and_never_answers_from_its_identical_twin` (flag on); `test_flag_off_named_revoked_source_keeps_the_existing_baseline_behaviour` (characterises the unchanged flag-off behaviour) | pass (was failing before the fix) |
| named but superseded | `test_named_superseded_only_version_abstains`; `test_superseded_predecessor_never_enters_candidates_or_context` (predecessor text never in the prompt, both flags; never in the routed versions) | pass |
| named source outside the authorized scope | `test_named_source_outside_scope_is_refused_not_widened` (both flags; no search, no model call); `test_inference_never_leaves_the_authorized_scope` (every search scope is inside the boundary; the out-of-scope document's text never reaches the model) | pass |
| ambiguous title or date | `test_ambiguous_title_is_inactive_and_changes_nothing` (mode `none`; prompt identical to flag off); `test_date_only_question_identifies_the_document_softly` (one global search, then one scoped leg inside exactly one document, signal `date`) | pass |
| two byte-identical documents | `test_byte_identical_copies_stay_distinct_and_unnamed_routing_is_deterministic` (3 fresh services, same canonical, the twin recorded as shadow, both ids still resolve), `test_naming_the_copy_selects_the_copy_...` | pass |
| near-duplicates | `test_near_duplicates_are_never_collapsed` (both distinct documents routed, the identical copy only as a shadow) | pass |
| missing document metadata | `test_missing_document_metadata_falls_back_without_broadening` (`stale_index`, one unscoped search, scope never widened under a boundary) | pass |
| interrupted / cancelled query | `test_cancellation_during_routing_propagates_and_leaves_no_state` | pass |
| worker unavailability and recovery | `test_transient_database_failure_falls_back_then_recovers` (the resolver's index build fails with "database is locked": baseline answer, no half-built index cached; next question routes) | pass |
| flag off versus on | `test_flag_off_never_touches_the_resolver_and_matches_the_baseline_calls`, `test_flag_on_changes_only_the_additive_leg` (the first, global search is argument-identical) | pass |
| grants / provenance | `test_citation_grants_are_derived_from_the_scope_not_from_routing` | pass |
| partially named unavailable source | `test_partially_named_unavailable_source_should_not_be_silently_dropped` | **strict xfail**: documents a remaining gap (section 8) |

Additional: no background work (`test_routing_starts_no_threads_or_tasks`: no thread is started and none outlives the call).

## 4. Flag-off compatibility assessment

1. **Observable equivalence.** `mb1b_flagoff_compare.py` runs 8 questions (inference, ambiguous, date-only, revoked, superseded-only, explicit `(1)`, punctuated name, superseded-with-successor) and prints every `hybrid_search` call (query, scope, `top_k`, extra arguments), the model prompt and the result fields. Output on `b75eb07`, on this branch with the flag unset, and with `DOCKET_DOC_IDENTITY_ROUTING=off` is **byte-identical** (18,085 bytes; `diff` empty). The same run with the flag on differs only where inference or the unavailable-source rule applies (5 of 8 questions); the two explicit-name questions are identical.
2. **Code review of the flag-off branches:** `extract_signals(..., verbatim_names=False)`; `_get_doc_layer` returns a layer only for the pre-existing flags or the new one; `identity_on` is false so the pre-existing `routed_scope` branch is unchanged; the new abstention is inside `if identity_on`.
3. **Residual differences with the flag off:** import-time loading of two modules (D1); `FLAG_SETTINGS` in the eval manifest lists one more setting. Neither changes query behaviour.
4. **Existing suites** (section 6): identical pass counts before and after.

## 5. The fix, and why it is minimal

`service.py` `_ask_fast`, inside the flag-on branch only: when the identity decision's reason is `named_source_unavailable`, return a `QueryResult` with `abstained=True`, `abstention_reason="SOURCE_UNAVAILABLE"` (an existing `AbstentionReason`), a fixed message, `validation_warnings=["the named file is not available"]`, no citations and no model call. It reuses the response shape that the named-file-outside-scope and empty-named-file cases already use. No new field, no protocol change, no change to the retrieval algorithm. (The baseline search has already run by then; skipping it would require reordering existing code, which was not done.)

## 6. Test runs (exact runner output)

| Run | Command (from `backend/`, `PYTHONPATH=$PWD/src`, `-p no:cacheprovider -q`) | Final line |
|---|---|---|
| New + M-B1 routing tests | `pytest tests/unit/test_doc_identity_routing.py tests/unit/test_doc_identity_service_path.py` | `43 passed, 1 xfailed in 9.77s` |
| Relevant existing suites on `b75eb07` | 17 unit files (document layer, query signals/scope/service/routing/trust, KAG x5, citation grants, run isolation, hybrid retrieval, version isolation, status, worker protocol) + `tests/integration/test_query_service_agent_routing.py` | `442 passed in 67.96s` |
| Same 18 files on this branch | same command | `442 passed in 62.50s` |
| Full `tests/unit` + `tests/integration` on this branch before the xfail test was added | | `2561 passed, 1 skipped in 449.43s` |
| Full `tests/unit` + `tests/integration` at the checkpoint commit `9b7c424` | | `2561 passed, 1 skipped, 1 xfailed in 451.77s` |
| Full run on an export of `b75eb07` (`backend`, `evals`, `scripts`) | | `1 failed, 2515 passed, 3 skipped in 420.93s` |

The 1 skip is an existing integration test that needs a reachable Ollama. The single failure and two extra skips in the `b75eb07` run are artefacts of the export, not of the code: the failing test (`tests/unit/eval/test_eval_lanes.py::test_ci_workflow_is_valid_yaml_with_cpu_only_commands`) reads `.github/workflows/ci.yml`, which the export does not contain; it passes on this branch. The collected-test difference (2563 here versus 2519 there) is exactly the 44 new tests (23 + 21). Not run: `tests/e2e`, `tests/gpu`, and the Rust crates (not modified; the daemon tests need a Rust build).

Coverage mapping for the requested suites: routing unit tests = `test_doc_identity_routing` (23), `test_document_layer`, `test_query_signals`; query-service integration = `test_doc_identity_service_path` (20), `test_query_service`, `test_query_scope`, `test_query_service_agent_routing`; source/version authorization = `test_hybrid_retrieval`, `test_index_version_isolation`, `test_query_scope`; citation/evidence grants = `test_citation_grants`, `test_query_trust`, `test_query_run_isolation`; lifecycle = `test_worker_protocol`, `test_status_service`, `test_kag_lifecycle*`.

## 7. Cancellation, lifecycle and resources

**How cancellation works (read from the code).** There is no cooperative cancellation in the Python engine. `docketd` owns it: `CancelToken` -> `Worker::terminate` -> SIGTERM then SIGKILL to the worker's process group (`app/docketd/src/worker.rs`), a queued task is dropped before it runs, and a result that arrives after a cancel is discarded (`tasks.rs`, `Ok(_) if cancel.is_cancelled()` -> `Cancelled`). `docket.interfaces.worker` has no cancellation code.

Findings for the identity routing:
- **No late success from routing.** Routing is synchronous inside `ask`; a `BaseException` (what a signal handler or an interrupt raises) propagates out of `identity_route` and `_identity_leg` because both catch only `Exception`. Tested: `KeyboardInterrupt` inside `IdentityIndex.decide` propagates, no model call happens, the cached index is untouched, and the same service answers the next question. In the real daemon the process is killed and the answer is discarded by the daemon regardless.
- **No background work.** `identity.py`, `layer.identity_route` and the new service code contain no thread, executor, task or subprocess; a test asserts no thread starts. Nothing survives a kill because nothing is persisted: the identity index is a per-process cache, rebuilt from SQLite.
- **Error semantics.** Any routing `Exception` yields reason `error` and the baseline pool (tested with a simulated "database is locked"). A named-unavailable question now ends as an abstention, not an exception, like the existing named-file abstentions.
- **R2b evidence grants are unaffected.** `evidence_grants` are computed in `ask` from `scope_sink["ids"]`, which `_ask_fast` sets from the explicit/boundary scope *before* routing; the identity leg only adds chunks inside that scope (it intersects with it) and never writes the sink. The worker forwards grants per citation; the daemon binds them to the task. The test checks grants and citations never reference a revoked, superseded or out-of-scope version.
- **Limitation:** daemon-level cancellation (killing the worker mid-routing, task state, grant release) cannot be exercised without a Rust build and a running `docketd`, and no Rust file was changed. **Reproducible scenario:** build `docketd`; point it at a scratch data directory containing the synthetic library from `_doc_identity_library.build_library`; start the worker with `DOCKET_DOC_IDENTITY_ROUTING=on`; submit `query.ask` for "Under the Supply Agreement dated March 3, 2019 with Orion Works, Inc., what is the governing law?"; cancel it immediately and again after the first progress event; expect `cancelled`, a restarted worker (`restarts` unchanged), no answer event, and a following identical `query.ask` that succeeds with the same grants as with the flag off. The existing daemon fixture `app/docketd/tests/fixtures/fake_worker.py` can stand in for the worker to check task-state handling.

**Resources** (`mb1b_overhead.py`, real service path, synthetic 15-version library, CPU only, fake embeddings; one process per run, 3 alternating repetitions, 320 questions each, `VmHWM` growth over the query phase after one warm-up question):

| flag | peak RSS growth (MB), runs 1-3 | p50 (ms) | p95 (ms) |
|---|---|---|---|
| off | 16.0, 16.0, 16.2 | 3.97, 3.99, 3.99 | 4.57, 4.45, 4.54 |
| on | 16.9, 16.8, 16.7 | 4.14, 4.32, 4.11 | 7.93, 8.18, 8.17 |

Added cost on this small library: about +0.7 MB peak RSS growth, +0.2 ms p50, +3.6 ms p95. This isolates the fixed cost of the routing code and index build; it does not show scaling. Library-scale numbers from M-B1 (300 documents, real embeddings): +23 MB (off-to-off spread 74 MB), +59 ms p50, +90 ms p95. **Scaling risks not measured:** per-query `load_eligible_versions`, the stamp computation and the E2 scan over all ineligible versions are linear in library size and history (guard: 20,000 eligible documents, no time budget).

## 8. Named-but-unavailable: what the existing contract can carry

- **Today:** `QueryResult` has `abstained`, `abstention_reason` (closed `AbstentionReason`, including `SOURCE_UNAVAILABLE`), `validation_warnings` (free text), `scoped_to`, `answer`. The worker's `ask_metadata` forwards only `abstention_reason` when it is in the closed set, plus warnings that map to closed `warning_codes`; free-text warnings and `doc_layer` are not forwarded (`backend/src/docket/operations/status.py`, `interfaces/worker.py`). The Rust side (`docket-proto` `AskResult.abstention_reason: Option<String>`; `status_view.rs`) already renders `SOURCE_UNAVAILABLE` as "a source was unavailable".
- **Conclusion:** the existing metadata **can** carry the state safely: `abstained=true` + `abstention_reason="SOURCE_UNAVAILABLE"` + a plain-language `answer` reach the UI today with no protocol change. That is what the fix uses. Using it does **not** need a new warning code: the extra free-text warning is dropped by `ask_metadata`.
- **What it cannot carry** (future protocol/UI work, not invented here): which file was unavailable and why (revoked vs superseded vs not yet ready) as structured data; a distinct reason code (`SOURCE_UNAVAILABLE` today is also used for an unavailable *scope* source, `scope.py`); an offer to search the other available version. The sidecar `warning_codes` list would need a new closed code (for example `named_file_unavailable`) added in `WARNING_CODES` plus UI wording, and the `AskResult` UI would need to show it.
- **Remaining gap (strict xfail test):** a question naming two files where one is unavailable is scoped to the available one and answered without mentioning the other, with the flag off or on. This is the existing explicit-scope behaviour and is not changed here. A fix would extend the same unavailable check to questions that also name an available file. The agent path has no unavailable-source handling at all.

## 9. Recommendation

**The default-off code is safe to merge**, because:
- flag-off behaviour is observably identical to `b75eb07` (section 4) and all 442 relevant existing tests pass unchanged;
- with the flag on, every search stays inside the explicit scope/boundary, eligibility filters run before any signal, an explicit file always wins, routed candidates are additive, and any error falls back to the baseline;
- the one safety defect found (silent answer from other documents for a named unavailable file) is fixed and covered by tests that failed before the fix;
- nothing touches schema, protocol, the daemon or the UI.

**Merge conditions:** (1) correct D1 in `mb1_report.md` and describe the flag as an additive import; (2) keep the flag documented as experimental and independent of KAG-lite; (3) keep the xfail test so the partial-name gap stays visible.

**Not safe to enable by default** until: (a) the independent acceptance dataset below passes pre-registered criteria; (b) the partial-name and agent-path unavailable-source gaps are decided; (c) library-scale cost (eligible/ineligible scans per query) is measured at 5,000+ documents with the same separate-process RSS method; (d) the daemon-level cancellation scenario above has been run once on a Rust build; (e) a product decision on how the unavailable state is shown to the user (structured code and wording).

## 10. Design of the independent acceptance dataset (not built, not run)

Purpose: confirm Arm B identity routing for the fixed code on data that did not inform any fix. E-A4, E-B2 confirmation and the M-B1 development replay are development data only.

1. **Corpus (new, never used or inspected):** at least 400 documents from non-CUAD sources (public filings, standards, policies, manuals, statements), not seen as questions, distractors or fixture text in E-A1..E-B2/M-B1. Mix: 40% authentic PDFs (text layer, scanned with OCR, multi-column, tables), 40% text/DOCX, 20% HTML or email-like. Record the parser name and version; keep a paired PDF/text subset (about 40 documents) to measure parsing effects on title/date extraction.
2. **Controls built by construction:** (a) ambiguous titles: at least 30 groups of 2-6 documents sharing a title or date; (b) exact file names with punctuation: commas, parentheses, trailing dots, `(1)` copy suffixes, unicode, very long names, case variants; (c) same-company families: 25 companies with 3-8 documents each, including amendments next to base agreements and `Part1/Part2`; (d) byte-identical copies (different source ids, different folders, different names) and near-duplicates (a changed clause, a re-saved PDF, a reflowed text); (e) lifecycle: at least 3 sources, 1 revoked source, 10 superseded versions with successors, 10 deleted files, 5 files re-added mid-run, a file queued but not yet ready.
3. **Questions (written after the code freeze, by someone who has not read the router):** at least 600, with at least 250 naming no company; styles: file name verbatim, file name with a typo/case change, partial title, paraphrased title, role reference ("the supplier"), date-only, date range, counterparty-only, and user-written informal phrasing (typos, abbreviations, run-on, pronoun follow-ups); at least 120 questions naming an unavailable file (one per lifecycle case); at least 60 questions naming two files; at least 60 questions that name nothing and should *not* route. Gold: document id(s) plus verbatim span(s); a 150-question subset with human-labelled answer correctness.
4. **Measurements (separately):** document identity (correct / wrong / inactive / correct-by-identical-copy), wrong-document promotion into the final 12, Recall@12 and pool recall, unavailable-source handling (must abstain with `SOURCE_UNAVAILABLE`, zero ineligible chunks), scope isolation (zero chunks outside the scope), latency p50/p95, peak-RSS growth in separate processes, index build time at 400 and at 5,000 documents (synthetic scale-up).
5. **Statistics:** pre-register thresholds before any run; paired exact McNemar and a contract-clustered sign-flip test with documents as clusters; bootstrap intervals; guards on every subgroup above; report wrong-route rate with a Clopper-Pearson bound.
6. **Hygiene:** scratch directories only; freeze corpus hashes and question files before the first run; no code change after seeing results (a fix means a new dataset version).

## 11. Remaining blockers and limitations

- No untouched acceptance data (section 10). The 0.5 title-coverage threshold rests on one failure.
- Partial-name unavailable source and the agent path are not covered (section 8).
- Daemon-level cancellation untested without a Rust build; scenario given.
- Library-scale per-query cost and history growth of the E2 scan unmeasured.
- The new abstention is a plain answer plus a closed code; no structured detail for the UI.
- PDFs, OCR, DOCX and real-user libraries are untested; the routing relies on `documents.title`, `dates_json` and `doc_text`.
- The synthetic fixtures use deterministic fake embeddings: they prove scoping, authorization and fallback, not ranking quality.

## 12. Changed files in this checkpoint (commit `9b7c424`)

- `backend/src/docket/intelligence/query/service.py`: abstain on `named_source_unavailable` (flag on only).
- `backend/tests/unit/test_doc_identity_service_path.py` (new, 20 tests incl. 1 strict xfail), `backend/tests/unit/_doc_identity_library.py` (new, synthetic library builder and search spy).
- `evals/suites/experiments/mb1b_flagoff_compare.py`, `evals/suites/experiments/mb1b_overhead.py` (new), this report.

## 13. Reproduction

```
cd backend && PYTHONPATH=$PWD/src python -m pytest tests/unit/test_doc_identity_routing.py tests/unit/test_doc_identity_service_path.py -p no:cacheprovider -q
cd .. && git archive b75eb07 backend/src backend/alembic.ini | tar -x -C "$SCRATCH/base"
cd evals/suites/experiments
python mb1b_flagoff_compare.py --backend "$SCRATCH/base/backend" --tests ../../../backend/tests/unit > base.json
python mb1b_flagoff_compare.py --backend ../../../backend --tests ../../../backend/tests/unit > head_off.json && diff base.json head_off.json
for i in 1 2 3; do for f in off on; do python mb1b_overhead.py --backend ../../../backend --tests ../../../backend/tests/unit --flag $f; done; done
```
