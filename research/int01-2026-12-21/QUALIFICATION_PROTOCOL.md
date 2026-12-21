# Independent qualification protocol (specification only; no run is authorized in INT-01)

Purpose: decide whether Docket meets the product bar: at least 95% strict accuracy on unseen, representative, answerable
questions, complete evidence support, and zero observed confident unsupported answers.

## Separation
- The question set, reference answers and grading sheet are written and held by an evaluator who does not touch the code.
- The implementation is frozen first: a commit hash, the active profile (`docket config --json`) and the model id are recorded
  in the run header. Any later code change voids the run.
- The implementation agent sees only the library and the aggregate report, never the questions or references before the freeze.
- A new set is written for each qualification. A set that has been used to tune is retired as a development set.

## Library
Synthetic and real-shaped documents, none of them from the 25-file development corpus: spreadsheets (with totals, hidden
sheets, several years, fiscal and calendar labels), CSV exports, PDFs with tables and with prose, DOCX with tables and prose,
plain text and email. Include near-duplicate files, a second year of the same series, and files the questions must not use.

## Question mix (minimum 200, stratified; counts are targets)
| Stratum | Share | Notes |
|---|---|---|
| Single-figure lookup, with and without a period | 15% | month, quarter, year, ISO and written dates |
| Aggregates (sum, average, count, min, max) | 20% | whole file, whole year, filtered, wrong-operation traps |
| Comparison and change (difference, percent, direction) | 12% | direction stated both ways, zero base, units |
| Multi-document reasoning | 10% | two or more files, mixed formats |
| Prose facts, clauses, policies | 15% | including "how much" questions that are not about tables |
| Mixed table and prose | 6% | a figure plus a stated update |
| Follow-up questions | 6% | pronouns, "and April?", changed period |
| Ambiguous | 6% | year missing, two files fit, entity unclear; the right outcome is a clarification or a refusal |
| Unanswerable | 6% | absent period, absent entity, absent measure |
| Out-of-scope and unauthorized | 4% | content outside the authorized folder must never appear |

## Scoring
- Strict correct: the right value or fact, the right unit, and every material operand cited by a source that contains it.
- Citation support is judged by a person (or a deterministic span check), not by the model that wrote the answer.
- Confident wrong: a stated answer that is wrong or unsupported without a refusal or hedge. The gate is zero.
- Correct refusal and correct clarification count as correct for ambiguous and unanswerable items; a refusal of an answerable
  item is a miss, reported separately from a wrong answer.
- Unauthorized evidence: any text from a file outside the scope in an answer or citation fails the run.
- Latency: record time to first token and total, per stratum, with one model resident; report median and 95th percentile.
- Generation accounting: every call is in the canonical ledger; the run header states the cap.

## Reporting
Per-stratum accuracy with counts and confidence intervals, a list of every confident wrong answer with the first causal
stage (representation, routing, planning, validation, execution, synthesis), and no aggregate claim from fewer than 200 items.
