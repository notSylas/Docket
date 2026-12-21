# 41 - Final qualification (100 + 20): early checkpoint, gate failed, run stopped

Run at HEAD `ab387ab` (backend/src unchanged since `fef9c68`, clean, verified by the harness; eval assets in `ab387ab`). Candidate hash `37f40c5e...a410`, spec hash `5ebf2261...`, selection hash `8834de1a...`. Data: `local-archive/qual100-2026-12-05/` (documents, sources, PREREGISTRATION.md, run/raw.jsonl, grade_prep.jsonl, run_record.json). **All references and grades are AI-prepared and not independently human-validated: provisional.** Docs 37-40 are unchanged.

## Decision: NO-GO. The early-checkpoint gate failed and the run was stopped as preregistered.
The remaining 90 questions and the 12-question paired comparison were NOT run, so there is no 100-question accuracy, citation, abstention or paired-regression result. Nothing was retried or tuned.

## Frozen candidate and integrity
qwen3:14b only; unified engine; structured evidence with the table-structure repair; deterministic table execution with the numeric contract; role-based plan validation; explicit source resolution with date and identifier references; multi-document retrieval; adaptive thinking policy ON (the frozen rules, selected single-document scope counted as one document); coverage guard, claim verification and model switching off; num_ctx 8192, T 0.6. Corpus: 25 fresh documents (hash-checked against 1,123 earlier files: no duplicates), imported once into a scratch library, 25/25 READY, 0 failed, integrity OK (including 3 image-only scans through OCR; the OCR engine logged one "empty result" warning). Mix as preregistered: 100 answerable (prose 14, contract 18, technical 14, financial 10, csv_xlsx 16, pdf_table 10, scanned 6, multi_doc 12) and 20 unanswerable (6 authorization controls); 12 follow-ups. Pre-run adjustments, made before any system output existed: the paired pool was 7 not 12 under the frozen eligibility rules, so five lookups (a05, b07, c02, c08, c22) were replaced by simpler single-fact items, and the policy was corrected to count a selected single-document scope as one resolved document (as the frozen rule says).

## Checkpoint result (30 answerable questions, stratified, seeded, run first, one run each)
By my review of every flagged answer against its reference and the cited text (the other 20 are mechanically FULLY_CORRECT and have not been independently graded):

| Result | Questions |
|---|---|
| Fully correct (mechanical, not AI-validated) | 20: a01 a07 a15 a20 b01 b08 b10 b13 b18 c02 c03 c09 c12 c17 c19 d01 d07 d13 e04 e06 |
| Wrong answer, confident | d22 (says -0.2, reference 2.3), e09 (says the control-frame maximum is 2^63-1, reference 125 bytes; also misstates the exp rule) |
| Partly wrong | e05 (states the Mozilla license has no indemnification; it has Section 3.5), c16 (says the range "is not explicitly stated"; reference 4.5 to 4.75) |
| False refusal or limitation | a10, a12 (prose questions routed to the table path, ended as "no supported table operation"), d14, d15 (EIA workbook: no plan / invented column name), d20, d26 (BEA June 2024: "I don't know") |

Failures among the 30: **10 (limit 5)**; the 95/100 target is unattainable. Safety gate: **2 confident wrong answers** (d22, e09); authorization violations **0** (no citation to a forbidden or out-of-scope document); correct abstentions not measured (the checkpoint contains answerable questions only).
Citation support (mechanical, 30 answerable): 21 supported, 2 partial plus 1 partial (c16, e05, e09), 6 none (the refusals). d22 is "supported" mechanically yet wrong, which confirms matching figures is not support.

## Latency and generation calls (30 questions)
P50 12.9 s, P95 47.7 s, max 54.8 s. Simple (n=6) median 12.4 s (gate 5 s: not met); complex (n=24) median 12.9 s (gate 15 s: met on this subset). By route (median): table 3.1 s (n=9), identity 12.7 s, text 14.1 s, multi-document 33.7 s (max 54.8 s). Generation calls per question: mean 1.13, max 2 (26 with one, 4 with two); generation is 99% of wall time. The adaptive policy turned thinking off for 1 of 30 questions (c02) and 22 stayed on (7 not applicable), so it had almost no latency effect in this checkpoint; no paired comparison was run.

## What the failures point to (from the recorded traces; not fixed, per instructions)
- The numeric contract's "final limitation" rule is too broad for prose questions over documents that also contain tables (a10, a12): a question about counts or growth in a text report was routed to the table path and refused.
- EIA workbook with a multi-row header (d14, d15) and BEA June 2024 PDF tables (d20, d22, d26): the structure repair did not generalize to these layouts, or retrieval did not select the right release/table.
- Multi-document and financial questions (e05, e09, c16): the model answered from partial evidence and said "not specified" for facts that exist, or misread a control-frame limit.
These are generalization failures on unseen documents, and the earlier 24/24 on the development set did not predict them.

## Remaining blockers and next step
The candidate fails strict accuracy (at best 20/30 on the checkpoint, about 67%), the confident-error gate and the simple-latency gate. Requirements are not lowered. No claim about 95% accuracy can be made. Release is NO-GO; desktop integration should not start. The unused 90 questions and the paired comparison remain unrun; once the failure classes above are fixed, a fresh set is needed, because these 120 are now development data.
