# M-B4: multi-source answer completeness

Branch `m-b4-answer-completeness` (from `rust-app` `51e05c2`, which contains M-B1..M-B3), backend only. No schema, Rust, protocol, UI or dependency change. `kag_scoping`, `doc_routing`, `doc_identity_routing` stay `off`; the behaviour below does not depend on any of them.

## 1. Question

After M-B3 a question that names two or more available files searches inside their union and the fast path guarantees each file a chunk in the candidate list. Can an answer still look like a complete comparison while evidence from a required, named file is absent from what the model was given?

Short answer: **yes, in four places** (found by reading the code and confirmed with real `QueryService` fixtures that fail on `51e05c2`, section 5).

## 2. Root cause: where required-file coverage is lost

Line numbers refer to `51e05c2` (`backend/src/docket/intelligence/query/service.py`).

| # | Path | Where | What happens |
|---|---|---|---|
| L1 | fast | `_ensure_named_coverage` returns `keep + injected` (L509); `_ask_fast` then calls `_fit_prompt` (L940), which on a token-budget overflow does `included.pop()` from the tail (L1322) | The chunks that guarantee a file are *appended at the tail*, which is exactly what the budget fit drops first. A file the coverage step had just rescued is the first thing the prompt assembly removes. The model then writes a "comparison" from the other file. |
| L2 | fast | same function, a file with nothing retrievable | The coverage legs return nothing for that file (not indexed yet, or revoked/superseded between scope resolution and retrieval) and the step silently returns what it had. Nothing marks the file as missing; the answer is generated from the remaining file(s). |
| L3 | agent | `_ask_agent` L1481: the evidence is rebuilt from the agent's own `read_evidence` calls only (`_citations_from_agent_messages`) | M-B3 gave the agent the union scope but nothing checks that it *read* every named file. An agent that reads one file (or none) and answers produces an answer whose context lacks the others. The citation-repair prompt (L1495) is built from the same incomplete evidence. |
| L4 | both | `top_k`/budget | With more named files than `top_k` slots (or than the context window can hold) one chunk per file cannot exist; M-B3 only said "not guaranteed". |

Not a loss point (checked): citation filtering (`_finalize_answer`) acts on cited labels after generation and cannot remove evidence from the context; `_append_id_followups` and `family_filter` only add or filter within the retrieved set and run before the new check, which is applied to their output.

What is *not* claimed: that the answer is correct, or that it cites every file. Coverage here means "the model was shown evidence of every required file" (evidence presence). It does not mean the answer used it correctly (answer correctness), and it does not verify that each file is cited. Both stay open (section 9).

## 3. Coverage policy

"Required files" = the authorized versions of the files **the question itself names** (`signals.named_scope`, set only when two or more named files are all available and none is unavailable or unknown; the follow-up rewrite counts only when the question names none, M-B3). One group per file name: a byte-identical twin has a different name, so it is never in another file's group and never a substitute for a named file; a named twin is required in its own right. Groups are intersected with the selected boundary, so a mention can only narrow, never widen.

| # | Situation | Behaviour | Code / message |
|---|---|---|---|
| 1 | One named file, or none | unchanged (M-B1..M-B3) | n/a |
| 2 | Two or more named files, all available, `n <= top_k`, evidence for each | the final context holds at least one chunk of every file; the budget fit never drops the best chunk of a file | n/a |
| 3 | `n > top_k` (supported limit: `n <= top_k`, default 12) | refuse **before any search, model call or agent run** | `CONTEXT_BUDGET_EXCEEDED`, "Too many files were named to compare in one answer. Name fewer files, or ask about them one at a time." |
| 4 | Some required file has no retrievable chunk after retrieval (nothing indexed, revoked or superseded mid-query) | refuse, no model call, no partial comparison | `NO_EVIDENCE`, "No comparison was made: at least one of the files you named has no searchable content for this question, so an answer would not cover all of them." |
| 5 | Every file has a chunk but the token budget cannot hold one chunk per file | refuse, no model call | `CONTEXT_BUDGET_EXCEEDED`, "The context window is too small to include evidence from every file you named, so no comparison was made. Name fewer files, or ask about them one at a time." |
| 6 | **Agent** read evidence from only some required files | for each unread file one bounded scoped search (that file's authorized versions only, the fast-path primitive and filters, top 2); the answer is **re-written once** from the complete context through the existing answer generation and citation validation; the agent's own answer is discarded | n/a |
| 7 | Agent: a required file has nothing retrievable | refuse (as 4) | `NO_EVIDENCE` |
| 8 | Agent read every required file | untouched; no extra search | n/a |
| 9 | A named file unavailable / unknown / out of scope / ambiguous | M-B2/M-B3 refusal, before any search | `SOURCE_UNAVAILABLE` (unchanged) |

Properties: nothing names a file or a reason beyond "a named file"; the three new texts are constants; an unauthorized file never reaches this code (the M-B2/M-B3 gap check refuses first, with the existing neutral text, so existence is not leaked by the new messages); every search added runs with `scope_version_ids` equal to one file's versions intersected with the boundary and still passes through `hybrid_search`'s ACTIVE/READY filter and the resolver's authorization; a byte-identical twin is never searched unless its own name was typed; the decision uses no model call and no similarity beyond the existing hybrid search.

**Abstention vs caveat (decision).** A caveat ("only file A was considered") would need a new response field or UI treatment to be shown safely and not mistaken for an answer. The existing contract carries a closed `abstention_reason` plus the answer text, so the safe choice inside existing contracts is to refuse. A future "answer with the available files and say which one is missing" needs protocol/UI work (section 9); it was not invented.

## 4. Implementation

`backend/src/docket/intelligence/query/service.py` only (+170/-8):

- constants `NO_COVERAGE_MESSAGE`, `TOO_MANY_SOURCES_MESSAGE`, `CONTEXT_TOO_SMALL_MESSAGE`;
- `_required_groups` (the per-file groups from `named_scope`, intersected with the boundary), `_abstain_coverage`, `_represent_groups` (the best-ranked chunk of each required file and the files with none), `_agent_cover_required` (bounded per-file supplement for the agent path);
- `_fit_prompt(..., protected=frozenset())`: with no protected chunks the original tail-drop loop is untouched; with protected chunks the lowest-ranked *unprotected* chunk goes first, and if even the protected ones do not fit the budget wins and the caller abstains (the budget is never exceeded);
- `_ask_fast`: capacity check after the scope checks and before any search, coverage check on the final evidence, protected fit, coverage re-check on what the prompt kept;
- `_ask_agent`: capacity check before the agent runs, then the coverage step on the agent's evidence; when something was supplemented the answer is regenerated from the merged context (fresh citation labels from one `resolve_many`) and that prompt is also the citation-repair prompt.

Tests: new `backend/tests/unit/test_answer_completeness.py` (43 tests). The fast-path worst case is pinned deterministically (one file's chunks fill every slot, the other arrives only through the coverage step, the budget fits one chunk per file but not all). The scripted fake agent emits real `read_evidence` tool messages. No other test changed.

## 5. Before / after evidence

The new file run against an export of `51e05c2` (`git archive`, temp dir) and against this branch:

| Tree | Result |
|---|---|
| `51e05c2` (before) | **27 failed, 16 passed** |
| this branch (after) | **43 passed** |

The 16 that pass on both trees are the guards that must hold before and after (single named file untouched on both paths, twin never substituted on the fast path, exactly `top_k` files supported, a revoked named file still refused up front, follow-up with two files, the no-protection `_fit_prompt` unit test, flag defaults, and the agent that read every file is left alone). Failing before, by group (each x2 for flag off/on, except the unit test):

| Failing before | Shows |
|---|---|
| two- and three-document comparison under a tight budget | L1: the rescued file is dropped from the prompt |
| named file without retrievable evidence; revoked / superseded after resolution | L2: partial answer from the remaining file |
| agent read one document / read nothing; twin not substituted (agent) | L3: required file absent from the evidence the answer was written from |
| more files than `top_k` (fast, agent, follow-up); context too small | L4: no refusal; the model was called with an incomplete set |
| agent path: file without retrievable evidence | L3 + L2 |
| `_fit_prompt(protected=...)` | the unit-level mechanism |

Example, fast path before/after (`Compare A with B`, A's chunks outrank B's, budget fits one chunk per file): before the evidence block held only `TAMARIND_...`; after it holds a chunk of `TAMARIND_...` and of `VETCH_...`. Example, agent: before, an agent that read only `TAMARIND` produced an answer whose citation-repair prompt held only `TAMARIND`; after the model is called with both and the answer is written from both.

## 6. Test results (runner summary lines)

| Run | Result |
|---|---|
| New `test_answer_completeness.py` on `51e05c2` | `27 failed, 16 passed` |
| New `test_answer_completeness.py` on this branch | `43 passed` |
| Full `tests/unit` + `tests/integration` on this branch | `2722 passed, 1 skipped` |
| Baseline `51e05c2` (M-B3 integration) | `2679 passed, 1 skipped` |

Full `tests/unit` + `tests/integration` on this branch: **`2722 passed, 1 skipped in 482.65s`** (run with `PYTHONPATH=src:.` from `backend/`; the shared venv imports `docket` from the main checkout). 2722 = 2679 + the 43 new tests; no existing test changed or was removed. The one skip is the pre-existing PDF-corpus test.

Not run: `e2e`, `gpu`, and the Rust crates (nothing Rust-visible changed: `git diff 51e05c2..HEAD --stat` touches only `backend/` and `evals/`).

## 7. Flag-off compatibility and intentional behaviour changes

`mb1b_flagoff_compare.py` (8 single-file / no-file questions) against an export of `51e05c2` and this branch, flag unset: **byte-identical** (13,929 bytes each); with `DOCKET_DOC_IDENTITY_ROUTING=on` the record differs only on the identity questions, as in M-B1b. None of the 8 names two or more files, so none is expected to change.

The changes are intentional, apply with any flag value (query scope is on by default), and affect **only questions that name two or more available files** (`named_scope` of length >= 2):

1. More named files than `top_k` (default 12): previously searched (representation not guaranteed), now refused (`CONTEXT_BUDGET_EXCEEDED`).
2. A named file with nothing retrievable (fast or agent path): previously answered from the other file(s), now refused (`NO_EVIDENCE`).
3. Fast path: the best chunk of each named file is protected from the token-budget drop; if one chunk per file does not fit, refused (`CONTEXT_BUDGET_EXCEEDED`) instead of an answer without a file.
4. Agent path: a file the agent never read is supplemented and the answer is re-written once from the complete context (one extra generation call, plus one scoped search per unread file).

`_fit_prompt` without `protected` and every single-file or unnamed question are byte-for-byte the previous code path.

## 8. Cost (small scale, CPU only; `mb4_overhead.py`, 15 rounds, synthetic 14-version library, fake generation)

| Question | before p50 | after p50 | after p95 | SQL before / after |
|---|---|---|---|---|
| one named file | 3.9 ms | 4.0 ms | 18.0 ms (outlier) | 10 / 10 |
| no named file | 3.8 ms | 3.8 ms | 5.3 ms | 8 / 8 |
| two named files (fast) | 4.2 ms | 4.1 ms | 5.1 ms | 12 / 12 |
| three named files (fast) | 4.4 ms | 4.5 ms | 5.1 ms | 13 / 13 |
| two + a revoked one | 0.4 ms | 0.4 ms | 0.7 ms | 3 / 3 |
| two named files, agent read nothing | 0.4 ms (no evidence, no model call) | 7.1 ms | 8.5 ms | 3 / 14 |

The fast path adds no SQL and no measurable time (the check is in-memory over the evidence already resolved). The agent path pays one scoped hybrid search per unread required file plus one generation call, only when the agent left a required file unread. Embedding cost of those extra searches (one query embedding each) is not measured (needs a real embedding model).

## 9. Remaining answer-quality limitations

- **Evidence presence, not correctness.** The model is shown a chunk of every file, which does not make a comparison right. The chunk chosen for a file is its best-ranked one for the question (or the top 2 for a supplemented agent file); it may not contain the facts needed.
- **Citations are not required to cover every file.** `_finalize_answer` validates tags; an answer may still cite only some of the files shown. Enforcing per-file citations needs a policy decision on partial citation (abstain? retry?) that was not made here.
- **Agent regeneration replaces the agent's answer** when anything was supplemented; the agent's reasoning for that run is discarded (only its reads are kept). Streaming does not apply on the agent path, unchanged.
- **Agent: only files that are named are covered.** A question that implies several documents without naming them ("compare the two Hazelnut contracts") is not detected (M-B3 limit, unchanged).
- **Capacity.** Supported limit is `n <= top_k` with one chunk per file; at the default `top_k = 12` that is 12 files, in practice bounded earlier by `num_ctx` (8192) minus the answer reserve (1024): one dearest-chunk per file must fit, otherwise refusal 5.
- **No partial-answer mode.** Showing "answered from A; B unavailable" and a distinct reason ("too many files", "no searchable content") need a protocol/UI contract change. Today all three share the closed abstention codes plus constant texts. **Dependency recorded, nothing invented:** (a) an optional `missing_sources`-style field or structured warning for the UI, (b) distinct abstention reasons or a sub-reason, (c) a "retry with the remaining files" action.
- **Daemon-level cancellation** is untested without a Rust build; the new code is synchronous, stateless and runs before/after the existing agent call, so it adds no background work. The agent supplement runs after the agent finished, inside the same `ask` call.
- Unchanged M-B3 limits: unquoted or implied names, the file-name heuristic, library-scale cost of the ineligible-names query.

## 10. Recommendation for local integration

Safe to integrate locally into `rust-app`: backend-only, one source file plus tests and eval scripts, no contract change, flag-off output byte-identical for every input outside the changed class (two or more named available files), no added cost on the fast path, and the unsafe behaviours (L1-L4) are reproduced by tests that fail on the previous tree. A normal local merge is expected to be clean if `rust-app` has not touched `intelligence/query/service.py`; re-run the Python suites on the merged tree. Follow-ups, not blockers: per-file citation policy, a protocol/UI field for "which file is missing and why", and a real-embedding measurement of the agent supplement.
