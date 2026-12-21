# 30 - Required evidence coverage guard (E6.2)

Branch `feat/coverage-guard-e6-2` (from `feat/scheduler-e6-1` 0821c09). Experimental flag `coverage_guard_enabled`
(env `DOCKET_COVERAGE_GUARD_ENABLED`), default off, effective only with `unified_engine_enabled`.

## Flow
1. Decompose (no model call): requested facts from a closed vocabulary (term, governing law, effective date, renewal,
   notice period, liability cap, payment terms; 1-4 facts) x documents (the unified plan's resolved documents, or
   organisation names typed in the question whose distinctive word opens exactly one in-scope document).
   Otherwise `undecomposed`: the ordinary path, diagnostics only.
2. Classify each (document x fact) over the retrieved passages: complete (existing `fields.py` extractor or strong
   pattern), partial (passage is about the fact), missing, unresolved.
3. One scoped retry (shared with the unified engine's single retry) inside that document's authorized versions, with
   the fact vocabulary. Added passages are protected from prompt trimming.
4. What stays missing/partial: system-prompt limitation (fixed phrases only) plus a code-built note appended to
   a non-abstained answer ("did not clearly include X ... not necessarily what the document says").
5. Everything is recorded in `QueryResult.unified["guard"]`.

## Results (recorded E6.2 run; not rerun for this document)

Setup: single run per arm, N = 7 questions, qwen3:14b think-on, temperature 0.6, unified engine on, guard off then on, the
E5 smoke library (copy), answers read and labelled by the assistant (not an independent grader). Raw log:
`local-archive/e6-2-coverage-guard-2026-12-02/raw.jsonl`, `run.log`. Treat every number below as anecdotal.

| Q | Kind | Guard off | Guard on | Latency off -> on (s) |
|---|---|---|---|---|
| b04 | two documents, term of each (identity by party-name alias) | Fonterra part gave effective date, parties and subject matter but no term length | Fonterra term (five years, auto-renewing) now stated; guard recorded `limited` | 31.1 -> 23.9 |
| b01 | governing law of a named agreement | correct (Texas) | correct (Texas); guard `complete` | 25.6 -> 26.6 |
| m1 | liability cap, two named agreements | cap given for the first agreement; second agreement reported as having no stated cap in the provided context | same, plus a limitation sentence for the second agreement (cap not found in its retrieved passages); guard `limited`, one retry | 37.1 -> 47.9 |
| amb1 | "the Sponsorship Agreement" (ambiguous identity) | answered Florida law | same answer; guard `undecomposed` (no organisation name) so it did nothing | 21.3 -> 15.0 |
| a01 | governing law with an ERISA exception | correct, exception kept | same; guard `complete` | 12.7 -> 11.1 |
| a07 | term and renewal | correct | same; guard `complete` | 8.6 -> 9.3 |
| a06 | termination notice | correct (30 days) | same; guard `complete` | 10.4 -> 9.8 |

Latency over the seven: median 21.3 -> 15.0 s, max 37.1 -> 47.9 s. The median fell because b04 and amb1 happened to run
shorter in the second arm (generation time varies run to run at temperature 0.6); a single scoped retry itself costs about
10 s (one extra retrieval plus a longer prompt and answer). With N = 7 and one run per arm the median change is noise,
not a speedup; the max increase is the m1 retry path.

## What it demonstrably does
- b04 was the intended case (a required fact missing from retrieval, repaired by the scoped retry): the missing Fonterra term
  appeared in the answer after the retry. One example; it does not show the guard fixes the b04 class in general.
- Questions whose facts were already retrieved (b01, a01, a07, a06) were unchanged: classification `complete`, no retry.
- Where a fact stayed missing (m1, second agreement) the answer ends with a code-built limitation note instead of silence.

## Known problems
1. Dolphins false positive (b04): the party-name alias resolved a second in-scope document ("Miami Dolphins, Ltd.") and the
   guard classified its term as `partial`, so it appended "the retrieved evidence did not clearly include the term for
   Miami Dolphins, Ltd." even though the answer text had already stated the four-year term. The note was wrong about the answer
   it was attached to. Classification looks at the retrieved passages, not at what the final answer says.
2. Ambiguous identity is not handled (amb1): with no organisation name the guard is `undecomposed` and leaves everything to the
   ordinary path. It does not fix "the Sponsorship Agreement" style questions; E1 identity-first also returns none there.
3. Vocabulary is closed (term, governing law, effective date, renewal, notice period, liability cap, payment terms): any other
   requested fact is `undecomposed`.
4. Cost: when it triggers, one extra retrieval and a longer prompt (about 10 s here); m1 got slower (37.1 -> 47.9 s).
5. Evidence quality: N = 7, one run per arm, assistant-graded, same library already used for E5; no held-out data.

## Decision
Keep `coverage_guard_enabled` off. It is excluded from the E7 candidate (doc 31). Revisit only after the Dolphins-style false
positive is fixed (classify against the final answer, not only retrieved passages) and a larger set shows net benefit.
