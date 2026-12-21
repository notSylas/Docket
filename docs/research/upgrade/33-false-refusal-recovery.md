# 33 - False refusal recovery (E7b follow-up)

AI-prepared references, AI-graded (frozen rubric/pregrade), not independently validated. After this investigation the E7b questions are DEVELOPMENT data. Branch feat/false-refusal-recovery, commit 9d25505. Raw verification outputs: local-archive/false-refusal-recovery-2026-12-03/ (fix-run1, fix-run2); E7b raw data untouched.

## Classification of the 20 unified false refusals
| Cause | Count | Ids | Evidence |
|---|---|---|---|
| Row-grounding guard ("could not give a reliable answer from this table", table_rows.quoted_answer via QueryService._row_check) | 8 | f01-f06, m03, p02 | reply text; recall 1.0 for f01-f06 |
| Table engine integrity refusal (xlsx headerless columns; tables/engine.py "table cannot be read reliably") | 3 | d06, d07, d08 | reply text |
| Retrieval (passage not retrieved, "I don't know") | 6 | d04, d05 (CSV row chunks, routed text), p01, p04, p05, m02 | recall 0 (m02 0.5) |
| Extraction (FDIC cells dropped; retrieved, still "I don't know") | 2 | p03, p06 | recall 1.0 |
| OCR/chunk (suspected) | 1 | s02 | recall 0 |
Default arm: 8 of its refusals are the same row-guard reply (f01-f07, p02).

## Root cause
Row grounding (table_row_grounding, default on, shared by both arms) names a table row when the question contains an "identifier": any 4+ char token holding a digit. A calendar year ("2022") qualifies, and so does a year in the first-cell path. Any PDF-table row in the retrieved chunks whose cell holds that year then becomes a "named row" (Berkshire letters: garbled dot-leader rows such as `2021 . . . 29.6 ... 28.7`). The answer is then checked against it: numbers that appear only in other rows count as strays, and a cited passage that holds no named row fails cites_the_row. After one repair the guard replaces the answer with the quoted row. Prose questions that merely date their fact (f03 yen gain, f04 float, f06 record) were refused although the right prose passage was retrieved. A damaged year row would have produced the terminal "can't give reliable values" reply the same way.

## Fix
Setting table_row_years_need_table (default False; experimental). When on, a bare year names a row only if the question also refers to a table (table/row/column/schedule/spreadsheet). Identifiers (N-2097, SL-1001) are unchanged. Files: core/config.py, services/query/table_rows.py, services/query/service.py (_named_rows, 3 call sites), tests/unit/test_table_rows.py. Not a pure bug fix (a year-keyed table row could legitimately be asked about without the word "table"), and the guard is shared by default and unified paths, so it is flag-guarded and off. Not enabled in candidate.json: enabling is a decision for the owner. Terminal refusals (damaged required rows, engine integrity/units/incomplete data, scope) are untouched code paths.

## Verification (8 questions, flag on, qwen3:14b think on, single run, final code = fix-run2)
| id | E7b unified | fix run | pregrade |
|---|---|---|---|
| f01 | FALSE_REFUSAL (guard) | $90B / ($23B) / $96B | FULLY |
| f03 | FALSE_REFUSAL (guard) | $1.9 billion | FULLY |
| f04 | FALSE_REFUSAL (guard) | $147B to $164B | FULLY |
| f06 | FALSE_REFUSAL (guard) | record $30.8B | FULLY |
| p02 | FALSE_REFUSAL (guard) | guard still fires (question names Table I-A); first run: "I don't know" | still refuses |
| d07 | FALSE_REFUSAL (engine) | engine refusal unchanged | still refuses |
| f07 | FULLY | 3.4 / 4.9 percent | FULLY |
| c02 | FULLY | same answer, cites another chunk of the same template | CORRECT_UNSUPPORTED (mechanical citation rule; identity route, not touched by the fix) |
Fix-run1 (code before the first-cell-path year exclusion) gave the same labels (c02 FULLY).

## Counts and limits
Recoverable by this fix: 7 of 20 (f01-f06, m03); 4 verified fully correct (f01, f03, f04, f06); f02, f05, m03 not run (m03 retrieval recall 0.5, so full recovery uncertain). p02 stays refused (table question). Unrecoverable by it: 13 (engine 3, retrieval 6, extraction 2, OCR 1, p02). No new factual errors or safety regressions seen in 8 answers. Limits: N=8, single run each, T=0.6, E7b questions now development data, AI-graded, no full rerun, candidate verify() would flag the new field as a stray override.
