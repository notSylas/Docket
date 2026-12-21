# DIR-02: source-preserving candidate construction (audit, ablation, fresh held-out)

Date 2026-12-06. Code: commits `cd03677`, `54afda6`, `ef4d361`, `9829f20` (A2P frozen here), `4034809` (fresh cases frozen), `e4c973a` (results). All flags off. Nothing pushed or merged. **AI-prepared and AI-reviewed: no human verification, no 95% qualification, no production-readiness claim.** DIR-01 and this work were done by the same model (the prompt calls the author "Codex"), so the audit is not independent.

## Verdict

| Mechanism | Verdict | Evidence |
|---|---|---|
| Source-supported representation (header years, aliases, qualifiers, captions) | **Continue** | Removing it loses 3 exposed wins (d21, d23, h09) and 1 fresh win (f23), and turns d26 into a confident-wrong; it also prevents a wrong answer. Alone (A1) it does not move strict accuracy. |
| Typed construction fixes (price-base years, count/difference cues, target truncation, integrity tolerance 0.25) | **Continue, extend** | Removing it loses 4 exposed wins (d21, d22, h06, h09). |
| Row scan (count across columns) | **Keep, narrow** | Exactly one case (d23). Zero effect elsewhere. |
| Instruction-word handling | **Revise** | +h02, but -d20 (dev) and -f17 (fresh); also the only thing that makes fx4 refuse. Net unproven. |
| Document affinity | **Reject as unproven** | Zero effect on every set. |
| Hybrid embedding ranking (A3) | **Reject as a decider** (as approved) | Two confident-wrong flips on exposed sets, a third on fresh (f03); one gain (d20). |
| A2P as a whole | **Does not generalise yet** | 8/12 dev, 9/10 held-out v1, but **6/23 on fresh v2 with 2 confident-wrong**. Requirement "zero confident wrong" is not met. |

The dev and held-out v1 numbers are exposed: both sets were used to find and fix the failures, so they measure regression, not generalisation. The fresh set is the only unexposed evidence, and it is negative.

## Phase A: audit of DIR-01 (frozen before any DIR-02 code)

Full record: `evals/dir01/results/audit_findings.json`, `audit_paired.json`. Confirmed: no model call in the candidate engine; authorization goes through `TableEngine.records(allowed)` before any content is read; no gold leakage; references re-derived from source files. Defects in my own DIR-01 report: **F1** d22 wrongly called inexpressible (oracle executes, 2.3; feasibility is 9/12) and corrected in doc 44; **F2** d20 was credited to the candidate though it ran the text path; **F3** dev "failure" labels came from an older 25-document run; **F4** held-out v1 shares documents with dev; **F6** d21 refusal is a false positive of the overlap guard, not an extraction error; **F7** h09 is a representation failure (spanning year header lost); **F8** d02 refusal on two blank `embark_town` rows is a deliberate safeguard; **F9** `percent change` fired a difference cue and `how many more` fired the count cue. The DIR-01 result stands: safe and fast, not more accurate.

## What changed (files)

`services/tables/candidates.py` (Variant presets A0/A1/A2/A2P/A3; projection, construction fixes, tie-only semantic guard), `projection.py`, `rowscan.py`, `semantic.py`, `captions.py` (`DocumentCaptions`), `engine.py` (opt-in `overlap_tolerance`, caption recovery), `integrity.py`, `core/config.py` (flags off), `services/query/service.py` (opt-in branch). Tests: 115 focused tests plus 18 new counterfactual cases pass. Evals under `evals/dir01/` (cases, builders, runner, `ablation_table.py`, `verify_provenance.py`, `component_ablation.py`, `results/dir02/`).

## Ablation (replay, zero generative calls, current code)

A0 = DIR-01. A1 = representation (year propagation, captions). A2 = A1 + aliases, qualifiers, construction fixes. A2P = A2 + document affinity, instruction words, row scan. A3 = A2P + hybrid semantic. Strict = answered with the reference value, computed from operands. FR = false refusal (a safe refusal on an answerable question is a failure). CW = confident wrong.

| Set (answerable) | A0 | A1 | A2 | A2P | A3 |
|---|---|---|---|---|---|
| Dev v2 (12), strict | 5 | 5 | 7 | 8 | 9 |
| Dev FR / CW | 7 / 0 | 7 / 0 | 5 / 0 | 4 / 0 | 2 / 1 |
| Held-out v1 (10), strict | 6 | 6 | 8 | 9 | 9 |
| Held-out FR / CW | 4 / 0 | 4 / 0 | 2 / 0 | 1 / 0 | 0 / 1 |
| **Fresh v2 (23), strict** | 6 | 6 | 7 | **6** | 6 |
| Fresh FR / CW | 16 / 2 | 16 / 2 | 14 / 3 | 15 / **2** | 14 / 3 |

Oracle recall (dev, 11 feasible): in the 32-program set 8 / 9 / 11 / 11 / 11; top-1 8 / 9 / 11 / 11 / 11 (A0..A3). No pruning loss. Held-out and fresh have no oracle program (not computed). Refusal-expected cases (4 per set): all refused, except fresh fx4 (A0-A2 answered a nonexistent "burn ward"; A2P/A3 refuse).

**Component attribution (leave one out of A2P, exposed sets, run once, not tuned):**

| Removed | Dev | Held-out v1 | Fresh |
|---|---|---|---|
| row scan | -d23 | none | none |
| document affinity | none | none | none |
| instruction words | +d20 | -h02 | +f17 but fx4 becomes confident-wrong |
| construction fixes | -d21 -d22 | -h06 -h09 | none |
| representation | -d21 -d23, d26 becomes confident-wrong | -h09 | -f23 |

Representation and construction are complementary: A1 (representation only) moves no strict case, and removing either from A2P loses wins, so the 6 A0-to-A2P wins (d21, d22, d23, h02, h06, h09) need both.

## A2P versus A3: exact paired transitions and reconciliation

The earlier summary "A3 improves dev and preserves held-out despite two regressions" mixed two metrics. Strict accuracy counts only correct answers, so a safe refusal turning into a confident wrong answer leaves strict accuracy unchanged. Exact transitions, A2P to A3:

- Dev: **d20** false refusal (ambiguous) to correct (gain). **d15** false refusal (ambiguous) to **confident wrong** (embedding preferred "Other" over "Total", 0.775 vs 0.744; lexical gap was 0.71, under the 0.75 margin). Strict 8 to 9; CW 0 to 1.
- Held-out v1: **h10** false refusal to **confident wrong** (rate vs level row). Strict unchanged (9 to 9); CW 0 to 1.
- Fresh: **f03** false refusal to confident wrong; **f07** ambiguous to engine safeguard (no change in correctness). Strict unchanged; CW 2 to 3.

So A3 has 1 gain and 3 safe-to-wrong flips across 45 answerable cases. The embedding cosines differ by 0.02-0.03, so no margin separates the right flip (d20, gap 0.70 to 1.00) from the wrong ones (d15, 0.71 to 2.0). I added a tie-only guard (semantic never overrides a lexical winner that already clears the margin); d15 and h10 were already inside the margin, so the guard did not change them. No further weight or margin tuning was done, as instructed.

## Counterfactual fixtures

`tests/unit/test_counterfactuals_dir02.py` (A0 and A2P, 18 cases, all pass) plus the 8 earlier fixtures: changed values, reordered columns, header-token permutation, unfamiliar headers, repeated labels (across sections and across documents), absent entity, absent period, wrong measure, incompatible periods, **Total vs Other** (base, reordered, values swapped), duplicate column names. These pass on tiny synthetic tables and did **not** predict the fresh failures, which came from structure the fixtures do not have (fiscal-year tokens, months-as-rows, operation vocabulary, small-document score floor).

## Fresh held-out v2 (frozen before any run)

27 cases (23 answerable, 4 must-refuse), written after A2P was frozen (`9829f20`) and committed (`4034809`) before any execution. Four new synthetic documents (long-format hospital CSV with a percent-change distractor column; sectioned municipal budget with repeated Grants/Other labels and per-section totals; months-by-stations rainfall sheet with "Other stations" and "All stations"; class-score CSV) plus new question types on four existing corpus files. References computed by `build_fresh.py` from the data, not by Docket. **Limitations:** AI-prepared, not human qualification; the two BEA PDFs failed to import into the second scratch library (writer-lock error in the PDF path), so the fresh library has no PDF documents and no PDF distractors; no oracle programs, so recall is not measured; scoped and unscoped questions are mixed.

A2P on fresh: 6/23 strict (26%), 15 false refusals, 2 confident wrong (f02, f08), 4/4 refusals correct. Failure classification (no case was reclassified to improve accuracy; a safe refusal counts as a failure):

| Class | Cases | Note |
|---|---|---|
| **Reasoning failure, confident wrong** | f02, f08 | f02: "longest average stay" answered as an average (the measure name `avg_stay_days` outvotes the superlative); f08: "increase between FY2021 and FY2024" answered as a count of two rows (no cross-column difference program exists, and a wrong one wins with margin 2.0). Both have complete provenance and are wrong. |
| Reasoning failure, operation vocabulary | f01 (add up), f09 (together), f16 (top), f20 (how many more) | Top program has the right rows but the wrong operation (average), score under the floor. |
| Reasoning/representation failure, period tokens | f05, f06, f09 | Question names FY2022/FY2023; the program targets the FY2021 column. Fiscal-year tokens are not bound as periods. |
| Representation, orientation | f10, f11, f22, f04 | Months as rows with the year only in the title; stations as columns; row-to-row difference over annual totals; percent-change column not reached. |
| Score floor on small documents | f01, f06, f09, f10, f11, f16, f17, f20 | The absolute floor of 5.0 was set on large documents; short headers give low IDF. Calibration, not tuned. |
| A2P regression | f17 | A0-A2 answer it; instruction-word penalty pushes the score to 4.69. |
| Ambiguity not diagnosed further | f03, f07 | Two programs within the margin; not checked whether the source is legitimately ambiguous. |
| Safeguard on missing source values | f18, f19 (and dev d02) | Blank cells in the filtered or measured column. The safeguard is deliberate and the reference ignores blanks, but each is an accuracy failure under the rule. |

Legitimate ambiguity was not demonstrated in any exposed case except possibly d20 (the same program exists in two BEA tables; if both tables hold the same value an agreement rule could answer, not implemented or tested).

## Provenance and authorization (every accepted numeric answer)

`verify_provenance.py` checks each answered case: table version inside the allowed scope and, when scoped, the cited document; version id, content hash and document name present and consistent; every operand has row and column ids, a source coordinate (PDF page and box, CSV record and column, or sheet and row), chunk ids and the stored cell text; operand rows and columns equal the oracle program executed through the engine (rows only for counts), program signature equals the oracle, and value equals the reference.

- A2P dev (8 answered) and held-out v1 (9 answered): **17/17 pass all checks**. A3: same, except the wrong answers d15 and h10 fail on value and program.
- Fresh A2P: 6 correct answers pass (no oracle: structural and value checks only); the 2 confident-wrong answers (f02, f08) pass every provenance check and fail only the value check. **Complete provenance does not imply a correct program.**
- Gaps: the operand `unit` is `None` for every file type; units exist only in header or caption text (for example "Thousand Megawatthours"), so unit correctness is not verifiable from the structured operand. Period and measure are verified through program equality with the oracle, which exists only for the dev set.
- Authorization: zero violations in all replay runs (A0, A2P, A3 on three sets) and in the 7 live runs; `records(allowed)` runs before any content is read, and a unit test covers an unauthorized version.

## End-to-end versus replay (existing inference budget)

Replay measures `CandidateEngine.run` only (authorization, generation, ranking, execution, rendering; retrieval excluded; zero generative calls): median 278 ms dev, 356 ms held-out, 11 ms fresh (small tables); p90 at most 681 ms; max 750 ms. A3 adds one batched embedding call on 3 / 1 / 4 cases (median +60 ms). The runner's `seconds_end_to_end` field includes a diagnostic unbounded generation and was **not** used. Live (`QueryService.ask`, A2P, flag on, 7 fresh cases): table route 0.06-0.95 s, no generative call; one question (f21) was routed to the text path (1 generative call, 7.2 s) and answered correctly there, which is **not** credited to the mechanism. The live loose grader marked f02 correct (a number in the text matched); the computed value 5.475 is wrong, so f02 counts as confident wrong. Generative calls used: 2 of the 12 allowed (warm-up and f21). Latency targets (simple 5 s, complex 15 s) are met on the table route; end-to-end accuracy is not.

## Remaining systemic failure mechanisms

1. **Operation inference is lexical.** Cue words miss ordinary phrasings (add up, together, top, longest, how many more) and a measure name containing "average" overrides the question's operation. Fixing this with phrase lists would violate the no-hardcoding rule; it needs a structural or semantic operation signal that is validated on unseen questions.
2. **No cross-column difference program** ("increase between FY2021 and FY2024"); a wrong program can win confidently instead of abstaining.
3. **Absolute score floor and margin are corpus-size dependent**; they were calibrated on large documents.
4. **Fiscal-year and year-less period tokens** (FY2022, months with the year only in the title) are not bound.
5. **Orientation**: entities as headers, periods as rows, row-to-row differences.
6. **Blank-cell safeguards** convert answerable questions into refusals; whether to allow documented exclusion of blanks is a product decision, not a tuning choice.
7. **Ranking cannot yet separate near-ties safely** (Total vs Other, rate vs level); the embedding signal in this repo is too weak for it.

## Recommendation

Keep A2P experimental and disabled. Do not present 8/12 and 9/10 as accuracy: they are exposed. The unexposed estimate is 6/23 with 2 confident-wrong. The next experiment should address mechanisms 1-4 on a new unexposed set and must first make wrong-but-confident selections impossible (an operation-cue disagreement or an unexplained measure/operation word should force abstention, which is a safety change and should be validated on its own). I did not start that work, per the scope of this task.
