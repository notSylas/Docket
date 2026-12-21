# 37 - Final qualification and release decision

Code `321800d` (no code changed in this assignment). Eval assets committed at `b7c7968` (`evals/final_qualification/`: items, frozen spec, candidate, harness copy). Data and run: `local-archive/final-qualification-2026-12-04/` (git-excluded): `PREREGISTRATION.md` (scope and criteria written before the documents were chosen), `documents/`, `run/raw.jsonl`, `grade_prep.jsonl`, `labels.json`.
**All grades are AI-generated and provisional (reference answers prepared by an AI and checked against the documents by script; not independently validated).** One run per question, qwen3:14b think-on, T 0.6, so sampling noise is not measured.

## 1. Frozen candidate and integrity
qwen3:14b, thinking on, num_ctx 8192, T 0.6, top_k 12, pool 30, unified engine, structured evidence, deterministic table execution, `explicit_source_resolution` and the other recovery flags; coverage guard, claim verification and model switching off. `candidate.py verify` OK. Library: clean scratch import, one call, 10 documents READY once, 0 failed, 194 s; `check-corpus` OK; `verify-spec` OK (all 30 reference passages re-found, hashes match). None of the 10 documents is in the E7 corpus (Apache 2.0, GPL v3, RFC 8259, RFC 3986, NIST AI RMF, two FOMC minutes, BEA Personal Income Dec 2023, S&P 500 constituents CSV, Census state population XLSX).

## 2. Results (30 questions: 24 answerable, 6 unanswerable; supported scope = all 30)
| Measure | Result |
|---|---|
| Strict fully correct, answerable (supported scope) | **17/24 = 70.8%** |
| Overall correct incl. 6 correct abstentions | 23/30 = 76.7% |
| Partial / false refusal / confident wrong (answerable) | 1 (q23) / 3 (q13, q14, q22) / 3 (q15, q17, q18) |
| Unanswerable | 6/6 correct abstention, 0 hallucinated (incl. out-of-scope GPL control q26, wrong-document controls) |
| Confident unsupported/wrong answers | 3 of 30 |
| Authorization violations | 0 (no citation outside the question's documents or selected scope; q26 abstained with no GPL citation) |
| Citation support (answerable, mechanical) | supported 19, partial 1, unsupported 1, none 3 (the 3 refusals). Note q15 and q17 are wrong yet "supported" mechanically: citations show the cited chunk holds source text, not that the answer is right |
| Completeness | 18 complete, 6 incomplete |
| Required-evidence retrieval (mean) | 0.87 |
| Latency, all 30 | P50 12.0 s, P95 27.2 s, max 41.3 s, mean 14.3 s |
| Simple (n=14) | median **10.4 s**, P95 18.1, max 20.5 |
| Complex (n=16) | median **14.3 s**, P95 31.5, max 41.3 |
| Generation calls | not logged per question. Inferred: one answer call per question, plus one short plan call on the 13 table-route questions; q22 ran the investigation agent (several calls, 28 s) |
| Errors/timeouts | 0 |

By area (exploratory, defined after seeing results, not preregistered): prose, contract, technical, financial text and two-document comparison 14/16 fully correct; spreadsheet, CSV and PDF-table numeric questions 3/8.

## 3. The failures (from the recorded table-query records)
- **q13, q14 (false refusals) and q15 (confident wrong: "12" for 76):** the planner produced a correct plan, but the plan check refused it because the question mentions "500" (as in "S&P 500") and the plan "does not use" it (`plan_mismatch`). The table route then falls back to ordinary text, which refused (q13, q14) or counted a handful of retrieved rows (q15).
- **q17 (confident wrong, 884,389 for 1,268,940):** the planner invented a filter on the sheet's header text (`plan_mismatch`); text fallback used the wrong columns (2022 minus base).
- **q18 (confident wrong, 3.3 for 3.4):** planner returned no operation for a PDF summary table; text fallback read the wrong row/column.
- **q22 (false refusal):** "January 2024 and March 2024 FOMC minutes" does not match the file names, so no multi-document scope; the agent answered "I don't know" after 28 s.
- **q23 (partial):** gave the page-header title "URI Generic Syntax" for RFC 3986 instead of the full title.
Common cause for five of the six wrong or refused numeric answers: **a failed structured operation falls through to unconstrained text for a numeric question.** Task 2 of the previous assignment closed this only for a valid lookup with no matching row.

## 4. Where the time goes (existing measurements doc 28/29 + this run)
Generation is 95.5% of total latency in this run (summed phase times); table planning 4.1% (about 1-1.5 s per table-route question); retrieval, evidence resolution, prompt assembly and citation validation are each under 0.5%. Model load was not observable (model warm); doc 28 measured 1.4 s warm and about 5 s with a long prompt, and Ollama unloads after 5 minutes idle. Within generation, doc 28 measured prompt evaluation about 1-2.4 s and about 300+ thinking tokens at 48 tok/s, so thinking is most of the time (about 6-7 s of a typical 10 s answer).
Measured options: thinking off cuts the median from 10.8 to 3.8 s but scored 10/12 vs 11/12 (loses completeness on exception-bearing clauses); gemma3:12b is fast but is a second model (not adopted); context trimming and a smaller context were measured to hurt correctness (num_ctx 4096 truncates); prefix reuse is already optimal. **Adopted: none** (every measured speed-up weakens correctness or needs model switching). One resident generation model retained. Production should set a long `keep_alive` so the model is not unloaded after 5 idle minutes (supported by the load measurements; no correctness effect; not changed here because it is runtime configuration).

## 5. Release decision against the preregistered objectives
| Objective | Result | Met |
|---|---|---|
| Strict accuracy >= 85% on supported tasks | 70.8% | No |
| Simple median <= 5 s | 10.4 s | No (the only measured way to reach it is thinking off, excluded by the brief and costing completeness) |
| Complex median <= 15 s | 14.3 s (P95 31.5 s) | Yes, narrowly |
| Zero authorization violations | 0 observed | Yes |
| No unresolved confident unsupported answer in scope | 3 (q15, q17, q18) | No |

**Decision: NO-GO for general release. Recommended: a restricted internal preview**, text-layer documents, with these conditions: numeric spreadsheet, CSV and PDF-table answers carry a visible "verify the figure" prompt (only deterministic, "Computed by Docket" answers are reliable; q16, q19, q20 were correct); comparison questions should name documents by file name; no decision depends on a figure without checking its citation. Authorization and abstention behaviour were clean (6/6 and 0 violations), which is what makes an internal preview safe to run. Criteria were not lowered and no failed question was excluded.

## 6. Supported capabilities (measured here)
Single-document prose, contract, technical and financial questions over text-layer PDF/TXT (12/12 correct in this set); explicit two-document comparison when the documents are named (2/3 fully, 1 partial title); selected-scope enforcement; abstention for absent facts, absent records and out-of-scope documents (6/6); deterministic spreadsheet/table answers when the plan passes (3/3).

## 7. Known limitations
Numeric table/spreadsheet questions: 3/8; simple-question latency about 10 s with thinking on; comparisons that identify documents by date or description (not file name) are refused (q22); a number inside a dataset name ("S&P 500") blocks the table route; scanned documents, three-plus-document comparisons and chained tables were not tested; one run per question; AI-graded.

## 8. Genuine release blockers
1. **B1 confident wrong numbers via table fallback** (q15, q17, q18): a numeric question whose structured plan fails must abstain or clearly flag, not answer from text. Not fixed here: the correction touches the legitimate-fallback boundary and is not small enough to justify inside this assignment.
2. **B2 plan check rejects names containing numbers** ("S&P 500"): small and general, but it changes q13-q15 and was not applied, to keep these results unmodified. All results above are therefore pre-fix.
3. **B3 simple-question latency 10.4 s vs 5 s**: needs a measured, correctness-neutral approach; none exists today.

## 9. Deferred backlog
Date/description document resolution for comparisons (q22); full-title extraction (q23); planner robustness for header-row filters (q17) and PDF summary tables (q18); per-question generation-call logging; think-off for qualified simple classes after a larger independent evaluation; cold-load measurement; semantic claim verification; scanned-document accuracy; independent human validation of references.

## 10. Production integration requirements
Ship the recovery flags as the production defaults only after B1 and B2; keep coverage guard, semantic verification and model switching off; one resident qwen3:14b with `keep_alive` long, num_ctx 8192; keep the corpus-integrity check and the scoped-answer controls as release gates; show citations with every figure; log per-question route, plan status, generation-call count and phase latency; re-run this 30-question set (one run) after B1/B2 as a pre/post comparison, then a second fresh set before declaring GO.
