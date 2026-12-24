# M-B1: safe document identity and default-off soft routing: implementation and verification report

**Written for:** the Docket owner, for review. Branch `m-b1-safe-routing` in the existing `Local_Agent-rust` worktree, created from `e-a1-retrieval-ladder` at `b75eb07`. Nothing pushed or merged. The feature is **off by default** and nothing was enabled anywhere.

## 1. Scope actually delivered

Implemented (production-compatible code, tests in the product suite):
- a deterministic **document identity resolver** (`knowledge/documents/identity.py`, new) and a **default-off soft routing leg** (Arm B of E-B2) behind `doc_identity_routing` (env `DOCKET_DOC_IDENTITY_ROUTING`, default `off`);
- an opt-in, punctuation-safe **verbatim file-name fallback** (E1b) in explicit scoping;
- 23 regression tests, a post-fix development replay harness and a peak-RSS/latency harness.

Not implemented, by instruction: Arm C / clause retrieval (no flag exists for it), KAG-lite changes, schema or migration changes, Rust daemon/protocol/UI changes, new dependencies or models. KAG-lite (`kag_scoping`) and the v1 `doc_routing` are unchanged and independent of the new flag.

## 2. Changed files (commits `b208ab4`, `df5c181`, `c1c8954` on `m-b1-safe-routing`)

| File | Change |
|---|---|
| `backend/src/docket/core/config.py` | new `doc_identity_routing: str = "off"`; added to `documents_build_enabled` (the resolver reads the document layer, same as `doc_routing`) |
| `backend/src/docket/eval/manifest.py` | flag recorded in the eval baseline manifest (`FLAG_SETTINGS`) |
| `backend/src/docket/knowledge/documents/identity.py` (new) | resolver, `IdentityDecision`, `IdentityIndex`, E2 check, RRF fusion and duplicate-preferring de-duplication |
| `backend/src/docket/knowledge/documents/layer.py` | `DocumentLayer.identity_on`, `identity_route` (never raises; eligibility, scope, E2, stale-index, size guard) |
| `backend/src/docket/intelligence/query/service.py` | `_identity_leg` and its call in `_ask_fast` (after the global hybrid, only when the flag is on and no file is explicitly named); `_get_doc_layer` also returns the layer when the new flag is on; `_query_signals` passes `verbatim_names` only when the flag is on |
| `backend/src/docket/intelligence/query/signals.py` | `verbatim_name_span` (substring search, no per-name regex compile) and `extract_signals(..., verbatim_names=False)` E1b fallback |
| `backend/tests/unit/test_doc_identity_routing.py` (new) | 23 tests |
| `evals/suites/experiments/mb1_replay.py`, `mb1_analyze.py`, `mb1_report.md` (new) | replay harness, summary, this report |

Untouched: all E-A1 to E-A4, E-B0, E-B2 and E-B2a artifacts (still untracked, not committed, not modified); the Rust daemon, wire protocol, desktop UI, SQLite schema and migrations; `hybrid.py`; `kag.py`; `routing.py` (v1); every `.worktrees/*` and the other worktrees.

## 3. Identity resolution (what is implemented)

Order of decision in `_ask_fast` with the flag on: caller boundary -> named file (existing explicit scoping, now also E1b) -> inference.

| Rule | Implementation |
|---|---|
| **E0** explicit scope overrides inference | `named_ids` non-empty -> the resolver is **not called** and no extra leg runs (same guard as the existing document layer). A caller boundary is intersected with eligibility before the resolver sees any document; the decision is re-checked against `eligible ∩ scope` (defence in depth, reason `scope_violation_blocked`) and the scoped search is intersected again with the boundary. |
| **E1** exact file name has precedence over title/substring | explicit scoping first (`extract_signals`, longest-match containment, exactly one survivor). With the flag on, **E1b** accepts the verbatim full file name with extension (commas, parentheses, trailing dots) at non-alphanumeric boundaries when the stem rules found nothing; a name that is a fragment of a longer name never matches. Inside the resolver a quoted full file name makes it **refuse to infer** (`explicit_name_present`). A title substring is never explicit. |
| **E2** named but unavailable | a quoted full file name that exists **only** as an ineligible version (revoked/tombstoned source, superseded/pending version) and for which no eligible file carries that name -> decision `named_source_unavailable`; it is never routed to a byte-identical or similar copy. The baseline search still runs unchanged; the trace records the reason. |
| **I1** inference never expands authorization | candidates come from `documents` rows of **eligible** versions (ACTIVE source, READY or TEXT_READY) **and** inside the caller scope; filtering happens before any signal is computed. |
| **D1** byte-identical copies | same `evidence_versions.content_hash`, distinct version ids = one *document group*. Canonical member by a fixed key (no `(n)` copy suffix first, then shorter file name, then lowest version id); the scoped leg searches canonical members only; all copies are recorded in the trace as `shadow_version_ids`; if the plain copy is out of scope the in-scope twin is canonical. De-duplication keeps the canonical copy's chunk; the key is (chunk hash, **file** hash), so the same boilerplate chunk in two *different* files is never merged. Applied to the fused pool only where a preferred copy exists (unrelated duplicates in the global pool stay as the baseline has them). |
| **D2** near-duplicates | different bytes -> never collapsed; they compete as separate documents (both may be routed, at most 2 groups). |
| **T1** title coverage | a route supported only by a title match must cover at least 0.5 of the question's own title phrase (`Media Content and License contract` no longer routes to `License Agreement`). Pre-registered parameter derived from one failure; **n = 1 evidence**. |
| **T2** ambiguity | more than 2 distinct-content documents at the top score -> `ambiguous`; below the 0.55 threshold -> `below_threshold`. |
| generic-word entities | party/company candidates must be capitalised runs found contiguously in the document head; lone generic words (document-frequency based), sentence fragments (`If the Company`), title-like runs and single words that are part of the matched title (`Capital` in "Capital Maintenance Agreement") never create a signal. |
| **V1** revocation/supersession | revoked, tombstoned, superseded and pending versions are absent from the index; the index is rebuilt when the eligible set or the `documents` table changes (stamp = count + hash of eligible ids + documents count/max id) and a decision is never served from a different eligible set. |
| stale/missing metadata | any eligible in-scope version without a `documents` row -> `stale_index` (baseline); more than 20,000 eligible versions -> `index_too_large`; null title/dates/parties never raise; any exception -> reason `error` (baseline). |

Content similarity is never used for identity; no `kag_*` table is read or written.

## 4. Default-off behaviour and fallback

- Flag off (default): `_get_doc_layer()` returns `None` unless another document-layer flag is set; the identity modules (`layer.py`, `identity.py`) ARE imported at service import time (corrected in M-B1b, D1) but no identity-routing logic executes, `extract_signals` is called with `verbatim_names=False`, and nothing in the call sequence changes (test `test_flag_off_is_identical_and_never_touches_the_resolver` makes the resolver raise if reached).
- Flag on: the global hybrid call is **identical** (same arguments); the routed leg is one extra `hybrid_search` inside the canonical routed versions (top 30, de-duplicated, cut to 6), fused with weighted RRF (scoped weight 1.5, k 60, as in E-B2 Arm B) into at most the same pool size. Chunks can only be **added**; the only chunks that can leave the pool are byte-identical twins of a routed canonical chunk (test `test_routing_is_additive_never_removes_global_candidates`).
- Any failure, `none` decision, stale index or error returns the pool unchanged (`test_failure_falls_back_to_the_baseline`, `test_leg_exception_returns_the_pool_unchanged`).
- Trace (`QueryResult.doc_layer["identity"]`): mode, reason code, rule names, signal names, score (2 dp), counts, version ids and shadow version ids, params version. **No question text, file names, titles, dates, parties or chunk text** (test scans the JSON for the fixture's private strings).
- Rollback: set the flag to `off`. Nothing persisted, no migration, no index to drop. The flag is read per call.

## 5. Regression tests (`tests/unit/test_doc_identity_routing.py`, 23 tests, all synthetic, scratch SQLite only)

| # | Requested case | Test(s) |
|---|---|---|
| 1 | exact filename with `(1)` | `test_exact_filename_with_copy_suffix_names_exactly_one_copy`, `test_service_named_copy_scopes_to_that_copy_only` |
| 2 | commas / punctuation | `test_punctuated_filenames_resolve_verbatim_and_only_with_flag` |
| 3 | byte-identical, distinct identities | `test_byte_identical_copies_distinct_ids_deterministic_canonical` |
| 4 | near-duplicates | `test_near_duplicates_are_not_collapsed` |
| 5 | ambiguous titles | `test_ambiguous_title_shared_by_many_documents_is_inactive`, `test_title_collision_requires_title_coverage`, `test_generic_word_and_fragment_entities_never_collide` |
| 6 | same-company siblings | `test_same_company_siblings` |
| 7 | explicit scope overrides inference | `test_explicit_scope_overrides_inference_and_never_widens` |
| 8 | named but revoked | `test_named_but_revoked_source_is_never_replaced_by_an_identical_copy` |
| 9 | superseded version | `test_superseded_version_never_routed_or_recorded` |
| 10 | stale/missing metadata | `test_missing_and_stale_metadata_fall_back`, `test_index_rebuilds_when_the_eligible_set_changes` |
| 11 | source-scope isolation | `test_scope_isolation_property` (60 random scopes x 5 questions; routed and shadow versions always inside scope ∩ eligible) |
| 12 | routing failure and fallback | `test_failure_falls_back_to_the_baseline`, `test_leg_exception_returns_the_pool_unchanged` |
| 13 | flag disabled | `test_flag_off_is_identical_and_never_touches_the_resolver`, `test_flag_on_is_independent_of_kag_and_doc_routing` |
| 14 | citation evidence identity after fusion | `test_fusion_keeps_the_canonical_copy_and_chunks_resolve`, `test_trace_carries_ids_and_counts_only` |
| 15 | no unauthorized document in the final context | `test_no_unauthorized_document_in_the_final_context`, `test_routing_is_additive_never_removes_global_candidates` |

**Results.** New file: **23 passed**. Existing relevant suites before the change (`test_document_layer`, `test_query_signals`, `test_query_scope`, `test_kag`, `test_citation_grants`, `test_query_run_isolation`, `test_hybrid_retrieval`, `test_index_version_isolation`, `test_kag_provenance`, `test_kag_lifecycle_m35`): 233 passed. After the change the **whole** `tests/unit` + `tests/integration` run (`-x`, 4 min) finished with exit code 0, 0 failures, 1 skipped, about 2,540 passing tests (the `-q -q` mode suppressed the summary line; the count is from the progress dots). Not run: `tests/e2e`, `tests/gpu` (need a model/GPU), and the Rust crates (untouched). Pre-existing failures: none observed.

Test-design caveat: the fake `hybrid_search` ranks by token overlap and honours `scope_version_ids`; the real legs' scope filtering is covered by the existing `test_hybrid_retrieval` / `test_index_version_isolation` suites, which pass. The cancellation case (a service-level `CancelledError` mid-leg) was **not** added: the new code keeps no module-global state (the index cache is per `DocumentLayer` and assigned only after a complete build), but that is argued, not tested.

## 6. Scope and version authorization evidence

- Unit: `test_scope_isolation_property` (60 random scopes), `test_explicit_scope_overrides_inference_and_never_widens` (every `scope_version_ids` passed to the search is inside the boundary; the routed document outside it is never searched), `test_no_unauthorized_document_in_the_final_context`, `test_missing_and_stale_metadata_fall_back`, revoked/superseded tests above.
- Code path: eligibility (`load_eligible_versions`: ACTIVE source, READY/TEXT_READY version) -> intersect with boundary -> resolver sees only those documents -> decision re-validated -> scoped `hybrid_search(scope_version_ids=...)` (every leg filters before top-k) -> fusion only mixes ids already produced by authorized legs -> citations validated by the unchanged `_citation_grants`.
- Development replay (section 8): the replay's `authz` check is the production `QueryService`; every routed version in the 188 development questions is eligible by construction (single source, all READY). **Revocation/supersession are verified only by the synthetic unit tests**, not by the development library.

## 7. Duplicate attribution: before / after

**Cause (from E-B2a):** (a) the experiment router's "named file" rule matched by substring, so quoting `X(1).txt` also marked `X.txt` named; (b) first-seen de-duplication then kept an arbitrary copy.

| Case | Frozen E-B2 Arm B (before) | Production path, flag on (after) | Production path, flag off |
|---|---|---|---|
| Berkshire `exclusivity` (quotes `...Endorsement Agreement(1).txt`), conf set | **fail** | **pass**, scoped to the `(1)` copy only | pass |
| Berkshire `noncompete` (same file) | **fail** | **pass** | pass |
| Berkshire `antiassignment` (same file) | pass (by order luck) | pass | pass |
| Aduro `governinglaw` (quotes the plain file; E-A4 gold = plain) | pass in E-B2 Arm B (it was the E-A4 KAG-lite K30 loss) | pass, scoped to the plain file only | pass |
| Aduro `expirationdate` ...`cb61dc` (no file quoted; gold = plain copy) | pass | pass (canonical = plain copy) | pass |
| Aduro `expirationdate` ...`9c5033` (no file quoted; **gold = the `(1)` copy**) | **fail** | **fail (strict)** / pass if byte-identical copies are accepted | pass |
| Aduro `antiassignment` ...`9c5033` (gold = `(1)` copy) | fail | fail (baseline also fails) | fail |

Honest reading: with the production explicit-scope path the quoted-`(1)` cases were already correct with the flag off; the E-B2 defect lived in the experiment router, which this implementation does not carry over (file names are resolved by explicit scoping or E1b, never by substring inside the router). The one remaining strict loss is a **labelling artifact, now the intended behaviour**: the question names neither copy, E-A4's gold names the `(1)` copy, and D1 deterministically routes the plain copy. Counting a byte-identical copy of the gold document as a hit the development replay has **0 losses**.

## 8. Development replay (post-fix; DEVELOPMENT, not confirmation)

Production `QueryService` retrieval stages on a scratch **copy** of the E-B2 development index (E-A4 library, 300 documents), CPU plus query embeddings only (about 17 s of embedding in total across all replay and resource runs; no generation). Baseline = the production path with the flag off (explicit file scoping included), so it differs from the E-B2 "arm A" (raw hybrid; 103).

| | flag off | flag on | gained / lost | exact McNemar | contract-clustered sign-flip |
|---|---|---|---|---|---|
| all-required-evidence Recall@12 (strict, document-aware) | 106/188 | **133/188** | +28 / -1 | 1.1e-7 | 5.0e-5 |
| same, byte-identical copies of the gold document accepted | 106/188 | **135/188** | +29 / 0 | | |

By style (off -> on): date-identified 15 -> 26 (of 39), title-only 16 -> 23 (35), named 17 -> 22 (32), named+sibling 26 -> 30 (44), exact filename 32 -> 32 (38; explicit scoping, no routing). Phrasing: formal 61 -> 72 (95), colloquial 45 -> 61 (93). Identity outcomes (188): routed correct 108, routed correct via an identical copy 2, **routed wrong 0**, inactive 40 (all `below_threshold`), explicit-scope questions (resolver not consulted) 38. For comparison the frozen E-B2 development result was A 103 -> B 134 (+32/-1) against the raw-hybrid baseline.

These numbers were obtained **after** the identity fixes were informed by these same questions (E-A4 development data and three confirmation questions): they are development evidence only. The frozen E-B2 confirmation result is not re-used, and no untouched confirmation was possible (section 10).

## 9. Performance and resources

Method: `mb1_replay.py rss` in **separate processes** (flag off / flag on, alternating, 3 repetitions each) on the development index copy. Each process opens the vector table, warms the embedding client and one global query, then records `VmHWM` before and after a fixed batch of 60 questions (retrieval stages plus chunk resolution, no generation). **Peak RSS growth in the query phase** = `VmHWM(after) - VmHWM(before)`, the originally specified metric (it includes the router index build, 300 documents, on the first routed query).

| Run | flag off: peak RSS growth (MB) | flag on: peak RSS growth (MB) |
|---|---|---|
| 1 | 473.7 | 486.1 |
| 2 | 450.7 | 470.9 |
| 3 | 399.4 | 436.6 |
| mean | 441.3 | 464.5 (**+23 MB**, range +12 to +37; off-to-off spread is 74 MB) |

Per-question latency (60 questions): p50 0.352 s -> 0.411 s (**+0.059 s**), p95 0.361 -> 0.452 s (**+0.09 s**) (runs 2 and 3: p50 +0.056 s and +0.062 s, p95 +0.075 s and +0.085 s). Routed leg alone (188 questions): p50 0.080 s, p95 0.099 s; inactive decisions 0.022 s p50; the router index build is about 0.07 s for 300 documents. Pre-registered bounds (p50 <= 0.10 s, p95 <= 0.25 s, router memory <= 150 MB) are met; the RSS delta is small relative to run-to-run noise, so it should be read as "no measurable large growth", not as 23 MB exactly. At 20,000 documents the index build and per-call stamp hashing scale linearly; not measured here.

## 10. Remaining limitations

- **No independent acceptance data exists for the fixed code.** The E-B2 confirmation set was used to find the duplicate defect and cannot serve as untouched evidence again. The title-coverage threshold (0.5) rests on one failure.
- **Ambiguous handles are barely exercised** by CUAD-style data (the E-B2 builder emitted only unique handles); the synthetic tests cover the rules but not realistic mixes.
- **PDFs and parser differences**: the resolver relies on `documents.title`, `dates_json` and `doc_text`; PDF/DOCX title/date extraction quality is untested here (E-B2 confirmation was text only).
- **Real documents**: all evidence is CUAD contracts or synthetic text; no real user library; no human-labelled answer accuracy; retrieval only.
- **Stale-index rule is strict**: one eligible in-scope version without a `documents` row disables routing for that question; libraries ingested without any document-layer flag have no rows and the feature stays inert (safe, but it needs `documents build`/the flag at ingest).
- **Named-but-unavailable** is reported only in the trace; the baseline search still runs over other documents (no user-facing warning was added: that would touch the answer/prompt path).
- **The scoped leg runs even when only the title matched weakly above threshold**; that is the E-B2 Arm B behaviour and is soft by construction, but wrong-document promotion beyond the 0 wrong routes observed (188 questions) has not been measured under ambiguity.
- Library-wide statistics (generic-word frequency, group counts) are computed from the whole eligible library, not only from the caller's scope; decisions use only in-scope documents, but a document outside the scope can influence the *generic word* set. No text is exposed.
- The agent path (`_ask_agent`) is not wired (design decision: first step is the fast path only).
- Cancellation was not tested at service level (section 5).

## 11. Recommended independent acceptance dataset

1. **New contracts, preferably non-CUAD**, never questioned or used as distractors in E-A1..E-B2 and not examined while fixing M-B1; at least 250 questions, >= 100 without a company name.
2. **Handles that are not unique by construction**: several documents with the same title or date, real sibling families, `Part1/Part2`, amendments next to base agreements, near-duplicates and byte-identical copies; measure wrong-route rate and wrong-document promotion under ambiguity (target: wrong routes <= 5% of activations, promotion <= 3%).
3. **Mixed txt, PDF and DOCX** with a paired PDF/txt subset; user-written and colloquial phrasing written after the code freeze; at least a 100-question human-labelled answer sample.
4. **Lifecycle set**: two or more sources, a revoked source, a superseded version and a file re-added mid-session; assert zero routed or cited ineligible versions.
5. **Scale check**: 5,000+ documents for index-build time, per-call stamp cost and peak RSS growth with the same separate-process method.
6. Pre-register before running; keep the E-B2 sets as development only.

## 12. Reproduction

```
cd backend && PYTHONPATH=$PWD/src python -m pytest tests/unit/test_doc_identity_routing.py -q
cd evals/suites/experiments
MB1_WORK=~/docket-mb1 MB1_SRC=~/docket-eb2 python mb1_replay.py prepare        # copies the scratch indexes; originals untouched
DOCKET_DATA_DIR=~/docket-mb1/dev-data python mb1_replay.py dev  --out ~/docket-mb1/out/dev.json
DOCKET_DATA_DIR=~/docket-mb1/dev-data python mb1_replay.py dups --out ~/docket-mb1/out/dups.json
DOCKET_DATA_DIR=~/docket-mb1/dev-data python mb1_replay.py rss --flag on --n 60 --out ~/docket-mb1/out/rss_on.json
python mb1_analyze.py
```
Raw outputs are in `~/docket-mb1/out/` (outside the repository). The harness refuses any data directory outside `MB1_WORK`.
