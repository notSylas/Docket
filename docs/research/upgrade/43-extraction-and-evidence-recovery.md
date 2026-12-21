# 43 - Extraction and evidence reliability recovery (without the intent layer)

Commits on `feat/pdf-table-recovery`: `7094816` (xlsx header band + section rows, kept), `3575e0c` (multi-row `in` aggregation, misrouting fallback), `af409ca` (per-ask evidence reserve, chunk-boundary bridging, retrieval-limit note), `8f436fa` (damaged PDF tables refiled from page text), `411aafe` (compact header repeat for long shared unit text). `7abfc48` (intent prototype) stays in the tree but is unwired, flagless and not part of the candidate; no mandatory intent call, no model switching, no new dependency. Docs 37-42 unchanged. **All references and grades are AI-prepared and provisional. Live evidence is 9 questions, one sample each; 12 of 12 real generation calls were used and d13, c17 and c16 were not run. No 95% claim can be made.**

## Correction to doc 42
d13 was correct at baseline as well as c17, so the prototype comparison was **2/8 baseline vs 4/8 prototype (net +2)**, not 1/8 vs 4/8. a10, a12 and c16 gained; d13 regressed. The conclusion (modest gain, intent layer not adopted) stands.

## Workstream results
**1. PDF extraction (BEA, Docling vs `pdftotext -layout` + word boxes).** Docling scrambles value columns on BEA Tables 1-7 pages (fused or shifted cells), and the integrity guard correctly refused them. Recovery (`table_text_recovery.py`) runs only on a table that already looks damaged and keeps the result only if every check agrees: each printed line splits into a label plus N values counted from the right, line numbers match on both sides, every value the parser read is found again, headings resolve to exactly N columns, and each new cell's text equals the PDF text layer inside the cell's box. Otherwise the table stays as parsed and refused. Results (saved Docling JSON, then real re-import): 2024_06 recovered 5 tables (headings Nov. 2023 ... June 2024 resolve; January personal saving 830.1; May durable goods 2.3), 2024_03 recovered 3, Dec 2023 recovered 4, the GDP release recovered 0 (no validated reading; stays refused). FDIC and other previously good tables were not touched (15 PDF table integration tests and 590 ingestion unit tests pass). Whitespace alignment alone was not accepted as proof. Limit: the GDP release also fails to import in the baseline (unchanged). A defect found afterwards: recovered Table 4's continuation chunks lost their month headings because the long shared unit text made the header too big to repeat; fixed in `411aafe` (header repeated without the shared text; verified on a one-PDF re-import: the d22 chunk now carries Nov. ... June). That fix has no live confirmation.

**2. Spreadsheet execution.** `in` filter (two or more labels, at most 12, one per plan, never in lookup or pairwise sides) selects named rows for sum, average, count, min, max; every listed label must match exactly one row, otherwise the plan refuses (`incomplete_data` or `ambiguous_row`), never a partial sum; the answer lists each operand with its citation. Verified on the original workbook cells: d14 = 158,383 + 132,928 + 118,430 = 409,741 (matches reference); d15 = 4,425,029 - 4,308,634 = 116,395 (matches); a missing month or bare label refuses.

**3. Execution fallback.** A refusal from the proposal stage (no supported operation, plan mismatch, unknown column or table, invalid plan) returns to ordinary text retrieval only when every offered table is a PDF table and the question engages none of them (no heading word, table number, row label or cell text). Spreadsheet or CSV tables, engaged questions, and every limitation (damaged, ambiguous, incomplete, unverified, no matching row) stay terminal. Live: a10 and a12 now answer from text.

**4. Evidence completeness (e09, e05).** e09: the RFC 6455 control-frame rule shared a ranking with RFC 7519 and fell below filler; both required passages were absent (exact match `[False, False]`) and are present after per-ask reserve (`[True, True]`). e05: the required passages were already in the evidence before and after; its failure is model-side. Chunk-boundary bridging completes a sentence cut by a chunk edge; any answer that says something is "not specified" gets a retrieval-limit note (no extra generation call).

## Live results (current candidate, one run each; baseline = checkpoint run)
| Q | Baseline | Candidate | Calls b/n | Time s b/n |
|---|---|---|---|---|
| a10 | refusal | **correct**, cited (2 chunks) | 1/2 | 0.7/17.7 |
| a12 | refusal | **correct**, cited | 1/2 | 0.3/14.8 |
| d14 | "I don't know" | safe refusal: planner wrote `January 2025`, not grounded in the question | 2/1 | 11.4/2.0 |
| d15 | refusal | safe refusal: planner named a column the table does not have | 1/1 | 3.1/2.4 |
| e09 | wrong, confident | false refusal: answer carried an invented citation id, validator abstained | 2/2 | 54.8/32.7 |
| e05 | wrong | **partial**: EPL correct and cited; MPL part wrong (says contributors are not required to indemnify; reference is Section 3.5) although the passage was retrieved | 1/1 | 19.9/20.8 |
| d22 | wrong, confident (-0.2) | **wrong, confident (0.2)**: the stored chunk lacked month headings (fixed afterwards, not re-run) | 1/1 | 40.9/25.6 |
| d20 | "I don't know" | "I don't know" | 1/1 | 12.0/25.6 |
| d26 | "I don't know" | "I don't know" | 1/1 | 24.2/30.5 |

Strict correct 0/9 -> 2/9 (a10, a12); one partial; one confident error remains (d22); five safe refusals/false refusals (d14, d15, d20, d26, e09). Execution-route correctness: a10 and a12 now reach text (previously terminal); the table path refused d14 and d15 safely; d20, d22, d26 went to text (the engine's table check refuses these questions: see below). Citation support: a10, a12 supported; e05 EPL part supported, MPL part not; d22 cited a chunk that held the right row but unreadable columns. No authorization violations (citations only from in-scope documents). Generation calls 12 in total for 9 questions (baseline 11); median latency 20.8 s vs 12.0 s (the baseline's fast refusals now spend a model call). Not run live: d13, c17, c16 (controls; budget exhausted).

## What the deterministic checks show beyond the live run
- d20: the value 830.1 is now in the table under the right label and month, but the stored row label is "Equals: Personal saving" and a lookup filter must be grounded in the question, so the table path does not answer; the text path answered "I don't know".
- d22/d26: the table check treats "percent change from ..." as a calculation request unless a column heading carries the phrase; in Table 4 the phrase is a block heading row, not a column heading, and a question never repeats the full block heading, so grounding fails. Fixing either means loosening validation (operator-prefixed labels, block headings); not done here, because each loosening needs its own control set.

## Remaining blockers
1. Table questions over recovered BEA tables still fail validation (row labels with operator prefixes, block headings). Needs a general rule plus controls.
2. Planner output quality on workbooks: ungrounded value (d14) and a column that does not exist (d15). The oracle plans pass; the planner prompt does not yet steer to the section-qualified labels (`Year 2025 / January`) and exact column names.
3. e09's answer used an invented citation id and was abstained; a retry or repair path for unknown citation ids could recover it (not built).
4. e05's MPL part: model misread present evidence.
5. d22 needs one live re-check after `411aafe`; the budget is spent.
6. Latency: median 20.8 s on this set; simple-question 5 s goal not met.
7. 95% is unproven and unreachable from 9 development questions; a fresh independent set is required after fixes. Release NO-GO.
