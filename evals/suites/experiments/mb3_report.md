# M-B3: complete multi-source resolution

Branch `m-b3-multi-source` (from `rust-app` `88bf941`, which contains M-B2), backend only. No schema, Rust, protocol, UI or dependency change. `kag_scoping`, `doc_routing`, `doc_identity_routing` stay `off`; the new behaviour does not depend on any of them.

## 1. Problems

After M-B2 two silent failures were left (M-B2 report L1, L2):

1. **Several available named files.** `extract_signals` scopes only when exactly one file remains, so `Compare "A" with "B"` ran an unscoped hybrid search over the whole library and could be answered from A alone, from neither, or from unrelated documents, while the question named both.
2. **A lone quoted file name the library never held** (`What does "NEVERINGESTED....txt" say?`) was answered from unrelated documents (strict xfail in `test_source_completeness.py`).

## 2. Source-resolution policy

"Explicitly named" is unchanged from M-B2: the full file name with its extension, the full stem in quotes, the stem next to a file noun, or the verbatim punctuation-safe file name. Title, company or party words are never a file reference. A mention is an identity hint, never an authorization: nothing below can add a version to the eligible set or widen the selected scope.

| # | Situation | Behaviour | Code |
|---|---|---|---|
| 1 | One named file, available | scope to it (unchanged) | n/a |
| 2 | **Two or more named files, all available, in the selected scope** | **one scope = union of their versions; the fast path guarantees each file at least `min(2, top_k // n)` chunks (one extra scoped search per under-represented file); the agent path runs every search inside the union** | n/a |
| 3 | Named files from the question and from a follow-up rewrite | the question's own names define the scope; the rewrite's names are used only when the question names none (a rewrite can never add a file to a question that names one) | n/a |
| 4 | Any named file unavailable (revoked, removed source, superseded-only, pending/failed) | refuse before any search/model call | `SOURCE_UNAVAILABLE` |
| 5 | **A quoted string that confidently looks like a file name (known extension, no sentence punctuation, name-like) that no version ever carried** | **refuse, alone or next to other named files** | `SOURCE_UNAVAILABLE` |
| 6 | Ordinary quoted prose (`"either party may terminate"`, `"Governing law"`, `"see the clause.pdf"`, `"notes: draft.txt"`) | never a file name; no refusal | n/a |
| 7 | A one-word quoted name (`"budget.xlsx"`) | counts as unknown only next to another named file (the same MIN_STEM_TOKENS rule that stops a one-word name scoping) | n/a |
| 8 | Several named files, at least one outside the selected scope | refuse; neutral text (M-B2) | `SOURCE_UNAVAILABLE` |
| 9 | A single named file outside the selected scope | existing message and `NO_EVIDENCE` | unchanged |
| 10 | Named file carried by an eligible version and by an older ineligible one | available (a re-ingested file) | n/a |
| 11 | **One file name carried by eligible versions of different sources with different content** | **ambiguous: refuse unless the selected scope leaves exactly one variant** (byte-identical copies, and versions of one source, are one variant) | `SOURCE_UNAVAILABLE` |
| 12 | Byte-identical copy of a named unavailable file | never a substitute | `SOURCE_UNAVAILABLE` |
| 13 | A `(1)` / near-duplicate copy named explicitly | the named file is the identity; the other copy is not implied (naming both covers both) | n/a |
| 14 | Agent path | same decision, before the agent is built into a run | same |
| 15 | Follow-up whose rewrite names an unavailable or unknown file | refuse | `SOURCE_UNAVAILABLE` |

Invariants: one constant, name-free refusal text identical for every reason (it cannot reveal which file, why, or whether it exists, including for out-of-scope or ambiguous names); the decision is taken before any retrieval, so no unauthorized or superseded chunk can enter candidates or context; every added search (the per-file coverage legs) runs with `scope_version_ids` equal to that file's versions intersected with the selected boundary, and `hybrid_search` still applies its own active/current filter.

**Duplicate names (decision).** The user asked for abstention when a confidently identified document cannot be uniquely resolved. A name shared by distinct sources with different content is exactly that case (row 11), so it refuses. The existing contract "a name held by several versions scopes to all of them" is kept for versions of one source and for byte-identical content, where nothing can be omitted or substituted.

## 3. Implementation

- `intelligence/query/signals.py`: `looks_like_file_name` (prose vs file name), `may_name_a_file` (cheap necessary condition: opening quote, file noun or extension-like text), `load_version_identity` (one bounded query used only for a name carried by more than one eligible version), `find_named_sources` now returns only confident unknown names, cached name tokens (`lru_cache`) so the scan does not re-split 40,000 names per question; `QuerySignals` gains `named_scope`, `named_variants`.
- `intelligence/query/service.py`: `_classify_named_sources` (replaces the inline M-B2 block in `_query_signals`: classification, union scope, ambiguity), `_named_source_gap` (adds the ambiguity rule), `_ensure_named_coverage` (per-file representation, fast path), one call in `_ask_fast`. The agent path needs no change: `run.scope_ids` is already taken from `signals.scope_version_ids`, which is now the union, and the M-B2 gap check precedes the agent.
- Questions that cannot name a file (no opening quote, no file noun, no extension-like text) skip the ineligible-names query entirely.
- Tests: new `tests/unit/test_multi_source_resolution.py` (78 tests); `test_source_completeness.py` (the two-available test now asserts the union scope, the L2 xfail became a passing test).
- No new retrieval primitive: the coverage legs are ordinary `_hybrid` calls with a scope.

## 4. Behaviour changes (intentional, any flag value; query scope is on by default)

1. Two or more available named files: previously an unscoped global search, now scoped to the union with per-file coverage.
2. A lone confident-looking quoted file name that the library never held: previously answered from the library, now `SOURCE_UNAVAILABLE`.
3. One file name carried by different-content files of distinct sources and not narrowed by the scope: previously scoped to all of them, now `SOURCE_UNAVAILABLE`.
4. M-B2's "available + quoted unknown name" refusal now requires the quoted string to look like a file name; `"see the clause.pdf"` next to a named file is no longer a refusal.

Everything else is unchanged. `mb1b_flagoff_compare.py` (8 questions: no two-available and no lone-unknown among them) is byte-identical between an export of `88bf941` and this branch, flag unset.

## 5. Before / after evidence

`tests/unit/test_multi_source_resolution.py` (78 tests, written for this change) run against an export of `88bf941` (`git archive`, temp dir) and against this branch:

| Tree | Result |
|---|---|
| `88bf941` (before) | **39 failed, 39 passed** (the passes are the guards that must hold before and after: quoted prose never refused, single named file, revoked/superseded refusals, flag defaults) |
| this branch (after) | `78 passed` |

Failing before, by group: two/three available files (scope and coverage, fast and agent), lone unknown quoted file name (3 phrasings, flags off/on), refusal text for the lone-unknown case, ambiguous same-name files, naming both byte-identical copies, follow-up rewrites with two available / one unknown file, the `looks_like_file_name` and one-word-name unit tests, the coverage-step unit tests, the ineligible-names skip.

## 6. Test results (runner summary lines)

| Run | Result |
|---|---|
| New `test_multi_source_resolution.py` on `88bf941` | `39 failed, 39 passed` |
| New `test_multi_source_resolution.py` on this branch | `78 passed` |
| 15 relevant existing files (routing, identity, source completeness, signals, scope, query service, run isolation, trust, agent tool enforcement, citation grants, evidence get, KAG lifecycle/provenance, worker protocol) on `88bf941` | `361 passed, 1 xfailed` |
| The same 15 files on this branch | `362 passed` (the M-B2 L2 xfail is now a passing test) |
| All 16 files (the 15 plus the new one) on this branch | `440 passed in 49.20s` |
| Full `tests/unit` + `tests/integration` on this branch | `2679 passed, 1 skipped in 472.17s` |
| Full run at `88bf941` (M-B2 integration report) | `2600 passed, 1 skipped, 1 xfailed` |

2679 = 2600 + 78 new tests + 1 (the former xfail now passes). The one skip is the pre-existing `test_docling_page_markers_real_pdf.py` (needs a local PDF corpus). Not run: `e2e`, `gpu`, and the Rust crates: no Rust-visible file changed (`git diff 88bf941..HEAD --stat` touches only `backend/` and `evals/`).

Flag-off compatibility: `mb1b_flagoff_compare.py` (8 questions) against an export of `88bf941`: the outputs are byte-identical (13,929 bytes each). None of the 8 names several available files or an unknown file, so none is expected to change; the intentional changes are listed in section 4 and covered by the new tests.

## 7. Fast-path and agent-path verification

- Fast path: scope equals the union for two and three named files; every recorded `hybrid_search` scope is a subset of the union; the prompt contains text from every named file; selected folder scope is intersected, never widened; a named file in and one outside the selected scope is refused with no search and no model call.
- Agent path (recording fake agent that captures `current_scope_ids` / `current_search_scope`): two available files run the agent once with `scope_ids` = `search_scope_ids` = the union; every refusal case gives the same answer text as the fast path and never invokes the agent; prose quotes do not refuse.
- Follow-ups: a rewrite naming two available files scopes to both; a rewrite naming an unknown file is refused (only the rewrite's own model call happened, no search); a rewrite that adds a second file to a question naming one is ignored.
- The real tool-level boundary and grant enforcement tests (`test_query_scope`, `test_agent_graph_tool_enforcement`, `test_citation_grants`, `test_evidence_get`) are unchanged and pass.

## 8. Performance

`evals/suites/experiments/mb3_perf.py`: synthetic names, scratch SQLite, CPU only. N eligible + N ineligible versions; "added" is the cost of `_classify_named_sources` beyond `load_eligible_files` (which every question already paid for scoping); p50 / p95 over 15 rounds, warm name-token cache. `sql` is the total statements per question including `load_eligible_files`.

| docs (eligible + ineligible) | question type | `load_eligible_files` p50 (existing) | added p50 | added p95 | SQL per question |
|---|---|---|---|---|---|
| 300 + 300 | plain (no quote / noun / extension) | 0.8 ms | 0.0 ms | 0.0 ms | 1 |
| 300 + 300 | one quoted available file | 0.8 ms | 0.8 ms | 0.9 ms | 2 |
| 300 + 300 | two quoted available files | 0.8 ms | 0.8 ms | 0.9 ms | 2 |
| 300 + 300 | available + unavailable file | 0.8 ms | 0.8 ms | 0.9 ms | 2 |
| 300 + 300 | noun but no name ('the document') | 0.8 ms | 0.8 ms | 0.8 ms | 2 |
| 5,000 + 5,000 | plain (no quote / noun / extension) | 14.4 ms | 0.0 ms | 0.0 ms | 1 |
| 5,000 + 5,000 | one quoted available file | 14.5 ms | 15.5 ms | 53.9 ms | 2 |
| 5,000 + 5,000 | two quoted available files | 14.5 ms | 15.4 ms | 50.0 ms | 2 |
| 5,000 + 5,000 | available + unavailable file | 14.7 ms | 15.5 ms | 16.7 ms | 2 |
| 5,000 + 5,000 | noun but no name ('the document') | 14.5 ms | 15.4 ms | 52.3 ms | 2 |
| 20,000 + 20,000 | plain (no quote / noun / extension) | 104.1 ms | 0.0 ms | 0.0 ms | 1 |
| 20,000 + 20,000 | one quoted available file | 112.0 ms | 67.9 ms | 119.4 ms | 2 |
| 20,000 + 20,000 | two quoted available files | 110.9 ms | 68.6 ms | 118.8 ms | 2 |
| 20,000 + 20,000 | available + unavailable file | 111.2 ms | 117.1 ms | 123.0 ms | 2 |
| 20,000 + 20,000 | noun but no name ('the document') | 112.9 ms | 67.7 ms | 120.3 ms | 2 |

Reading: a question that cannot name a file (no opening quote, file noun or extension-like text) adds **0 ms and 0 SQL statements**. A question that can add 1 statement (the ineligible names) plus a scan: 0.8 / 15 / 68 ms p50 at 300+300 / 5,000+5,000 / 20,000+20,000 against M-B2's 1.6 / 26 / 106 ms for the scan alone (M-B2 also ran the query for every question). Cold first call per process populates the token cache (about 120 ms at 20,000+20,000, once). Most of the remaining cost at 20,000 is the ineligible-names SQL (all superseded/revoked file names), which grows with library history; a cache would risk serving a stale availability decision (the failure this milestone removes), so none was added. The per-file coverage legs cost one hybrid search (one query embedding) per under-represented named file and only when the global scoped result lacks it; not measured here (needs a real embedding model).

## 9. Limitations

- **Agent coverage.** On the agent path the union restricts every search, but whether the agent actually reads every named file depends on the agent; there is no per-file coverage check on the agent's final context. Fast path only.
- **Heuristic filename test.** `looks_like_file_name` is deliberately conservative. Prose that contains a quoted name-like token with a known extension (`"Q3_2024.xlsx"` in an explanatory question) is read as a file name and refused if the library never held it; a lone one-word name is exempt.
- **Ambiguity wording.** A same-name ambiguity (row 11) shares the neutral "not available" text; a distinct reason ("several files carry this name") needs a protocol/UI change that was not invented.
- **More named files than `top_k`.** Coverage guarantees one chunk per file only while the number of files is at most `top_k`; beyond that the scope is still the union but representation is not guaranteed.
- **Unquoted or implied names** (a never-ingested name written without quotes or extension, "the revoked contract") are still not detected; a file renamed after revocation is not recognised.
- **Cost at library scale** grows with the number of superseded/revoked versions (ineligible-names query), 68-117 ms p50 at 20,000+20,000; no cache by design.
- **Daemon-level cancellation** remains untested without a Rust build; the new code is synchronous and stateless, adds no background work, and runs before any retrieval except the coverage legs, which are ordinary bounded `hybrid_search` calls inside the request.
- The coverage legs were exercised with the fake embedding gateway; ranking quality with a real model is not evaluated (not a retrieval-accuracy milestone).

## 10. Recommendation

Safe to integrate locally into `rust-app` (backend only, no contract change, full suite green): it removes the two remaining silent-partial/unrelated-answer paths for explicit file references, keeps the `SOURCE_UNAVAILABLE` contract, leaks nothing, leaves flag-off output unchanged for inputs that do not name several files or an unknown file, and adds zero cost to questions that cannot name a file. Follow-ups, not blockers: a distinct unavailable-reason in the protocol/UI (which file, why, ambiguous vs unavailable), a per-file coverage check for the agent path, and a name index if very large histories make the ineligible-names query matter.
