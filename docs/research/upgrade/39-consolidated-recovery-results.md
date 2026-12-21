# 39 - Consolidated intelligence recovery: implementation and results

Base `b7c7968`. Commits: `57318d9` (table structure), `b04fe6a` (role-based validation, numeric contract), `71824bb` (date and identifier document resolution, title front matter), `ff72875` (post-run fix for q20 and q22). Docs 37 and 38 are unchanged; this file records corrections. All grades are AI-assisted and provisional. The 30 questions are development data.

## Corrections to earlier reports
- Doc 37 said deterministic answers were reliable on q16, q19, q20. In the original run no question was answered deterministically; those were text answers (doc 38 section 2).

## What changed
1. **Structure.** XLSX: a row of years under a text header row joins the heading band, so caption/title rows are excluded and Census columns become `Population Estimate (as of July 1) / 2023`. PDF: section labels become parent context of their rows; a repeated sub-heading opens a new heading block. The engine disambiguates by parent path and block, ignores a leading sub-part dot when comparing, and still refuses true ambiguity.
2. **Plan validation.** Numbers are judged by role (identifier, document id, temporal, threshold, limit, quantity). Filter-value grounding is unchanged. Quoting a column heading ("percent change from the preceding month") is no longer a request to compute.
3. **Numeric contract.** Classes `computed`, `unresolved_intent`, `invalid_plan`, `ambiguous_data`, `no_matching_record`, `damaged_source`, `prose_fact`. A failed numeric structured query ends in a stated limitation with no LLM call. Tied to the existing recovery/unified settings; no new flag.
4. **Identity and retrieval.** Date and identifier references resolve against verified front matter and file names; each reference must fit exactly one authorized document. Title/author/date questions add the named documents' first chunk inside the existing budget.

## Deterministic verification (fresh 10-document scratch import, current code)
- 8 of 8 oracle plans (q13-q20) pass the real parse, `check_plan`, `check_only_table`, `execute`, `check_result`: Health Care; 1957-03-04; 76; 30503301; 1268940; 3.4; 0.3; -0.1. Log: `local-archive/accuracy-diagnosis-2026-12-04/oracle_plan_after_recovery.txt`.
- Still refused: invented value (SPOT), threshold with no filter, wrong threshold direction, ambiguous rows, damaged table, table outside the authorized scope, compute-percent-change, median.
- Unit and integration suites run (directly affected only): about 700 unit tests and 15 PDF table integration tests passed. The full backend suite was not run.

## Live run (one pass, 30 questions, code at `71824bb`, before the `ff72875` fixes)
Results: `local-archive/accuracy-diagnosis-2026-12-04/live_run/`.

| Measure | Result |
|---|---|
| Fully correct, answerable | **22/24** (92%); q02, q13, q14 carry citation caveats below |
| Correct abstentions | 6/6 |
| Failures | q20 (planner put the guessed value 0.4 in a filter; validator refused; limitation), q22 (date reference not resolved) |
| Confident wrong answers | 0 (was 3) |
| Authorization violations | 0 |
| Deterministic completion, numeric q13-q20 | 7/8 (was 0/8) |
| Plan accepted and correct | 7/8 |
| Latency, all 30 | median 8.9 s, P95 29.0 s, max 31.6 s |
| By route | table (9) median 1.8 s, max 3.1 s; text (11) 9.8 s; identity (7) 10.6 s; multi-document (3) 24.8 s |
| Simple (14) / complex (16) median | 10.5 s / 3.0 s |
| Generation calls | not logged. Deterministic answers made only the plan call (about 1-1.5 s); a limitation made only the plan call |

Citation notes: q13 and q14 are correct, cited to the answer cell and key cell, but the mechanical grader marks "unsupported" because cell chunks do not hold a whole source row. q02 is correct but cited a chunk without the number 60; Docket attached its own "check the source" note. Regression: q20 was a correct text answer in the original run and is now a safe refusal. Previously wrong/partial q15, q17, q18, q23 are correct.

**Acceptance gates:** 23/24 not met in the live run (22/24). Abstentions, confident-error and authorization gates met. Numeric deterministic gate not met for q20.

## After the run (not re-scored)
`ff72875` fixes the two live failures at their causes: a filter on a requested output column with a value not in the question is dropped and recorded (q20; other-column invented filters are still refused); a date reference that fits several documents (the BEA release date "January 26, 2024" also matched "January 2024") narrows to those sharing a content word with the question (q22). Verified without generation: replaying the live q20 plan through the real table path returns -0.1 as `computed`; q22 now resolves exactly the two FOMC documents and routes multi-document. Whether the q22 comparison answer is correct was not tested; no second live run was made, so the 22/24 above stands as the measured result.

## Remaining blockers
- A confirming live run is needed to score q20 and q22 (not done by instruction).
- Route comparison of the other 29 questions after `ff72875` differs from the live run for q09, q26 (text to identity/table) and q30; the live run used per-question scopes and the comparison did not, so this is not confirmed as a regression. Needs one check before any release statement.
- `normalize_plan` covers lookup and filter plans, not pairwise sides or aggregates.
- Simple-question median latency 10.5 s against a 5 s goal is unchanged; the model thinking time was not touched.
- No 95% general claim can be made from 24 development questions; a fresh set is required.
