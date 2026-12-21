# 36 - Combined recovery evaluation (E7 corpus, 60 questions, one run)

Branch `feat/pdf-table-recovery` @ `0b220df` (code), `7e76d7b` (frozen recovery candidate). The whole E7 corpus is **development data**, not a held-out benchmark. All reference answers are AI-prepared and all grades below are AI-generated (not independently validated). One run per question, qwen3:14b think-on, temperature 0.6: sampling noise is not measured. Raw data: `local-archive/e7-qualification-runs/recovery-2026-12-03/` (git-excluded): `raw.jsonl`, `grade_prep.jsonl`, `graded.json`, `labels.json`, `check_corpus.txt`, scripts.

## 1. Configuration (frozen separately, `evals/e7_qualification/candidate_recovery.json`)

On: unified engine, structured evidence, table queries, `table_row_years_need_table`, `spreadsheet_recovery_enabled`, `pdf_table_caption_context`, `explicit_source_resolution`. Off: coverage guard, claim verification (shadow and semantic), model switching. qwen3:14b, think on, T=0.6, num_ctx 8192, top_k 12, pool 30, no context trimming. The historical `candidate.json` and spec are unchanged (`candidate.py` gained only an `E7_CANDIDATE_FILE` override). The only answering change made for this run: the numeric source line label is the neutral "Cited source" (it matches numbers, it does not verify claims).

## 2. Integrity

| Check | Result |
|---|---|
| `harness.py verify-spec` | OK (all 20 document SHA-256 and every passage re-found) |
| Library | clean scratch import, one `import-corpus` call: 1 source, 20 documents READY once each, 0 failed, 1526 s, 133,583 chunks, no concurrent parsing |
| `check-corpus` before the run | OK (no duplicates, hashes match the spec) |
| Run | 60 rows, 0 errors, 0 timeouts, no retries |
| Historical E7b library | not available (it lived in a session scratchpad). Evidence it was clean: its import was one `import-corpus` call (the harness registers a source only if none exists), 20/20 processed 0 failed, and its chunk total is **133,583, identical to this clean library's**. Conclusion: the original comparison is trustworthy as to duplicate ingestion (an inference; the library itself could not be checked). |
| Earlier scratch libraries | the libraries of docs 35 and the combined-PDF-recovery evaluation (my own scratch) registered their folder twice; `check-corpus` flags them. They are not part of this comparison. |

Differences from E7b (stated, not corrected): the library was re-extracted with the current code (spreadsheet header repair, PDF caption context); five documents' extraction differs by design. The recovery run is one arm; E7b's two arms are not rerun.

## 3. Results (frozen E7b rubric; answerable n=50, unanswerable n=10)

| | Recovery | E7b unified |
|---|---|---|
| Strict FULLY_CORRECT | **32/50 = 64.0%** (CI 50.1-75.9) | 22/50 = 44.0% (31.2-57.7) |
| Adjusted FULLY_CORRECT (t04, t06 cited chunks verified to hold every fact; secondary) | 34/50 = 68.0% | 24/50 = 48.0% |
| Factually correct, citation support disputed (CORRECT_UNSUPPORTED) | 5 (t04, t06, d01, d04, d05) | 2 |
| PARTIAL | 2 (t08, s04) | 5 |
| INCORRECT_CONFIDENT (answerable) | 0 | 1 (d03) |
| FALSE_REFUSAL | 11 | 20 |
| Correct abstention (unanswerable) | 9/10 | 9/10 |
| Hallucinated (unanswerable) | 1 (u08) | 1 (u01) |
| Confident factual errors, all 60 | 1 | 2 |
| Wrong-source citation (a citation to a document outside the item's documents) | 0 questions | 8 questions |
| Semantic wrong-source (claim cited to a different permitted document) | 1 (s04: Plessy claim cited to the Brown opinion) | not assessed |
| Citation support, answerable (mechanical) | supported 32, partial 4, unsupported 4, none 10 | supported 24, partial 3, unsupported 11, none 12 |
| Required-evidence retrieval coverage (mean; n) | 0.757 (n=46; 4 refused before retrieval) | 0.687 (n=50) |
| Coverage 1.0 / 0 | 32 / 8 | 32 / 13 |
| Latency P50 / P95 / max / mean | 10.7 / 27.6 / 46.3 / 12.3 s | 10.9 / 38.8 / 57.5 / 15.4 s |

Paired against E7b unified, answerable FULLY_CORRECT: 11 only in recovery, 1 only in E7b, exact McNemar p = 0.0063 (development data, AI-graded, one run each; treat as indicative).

### By category (FULLY / answerable; E7b in brackets)

| Category | FULLY | Other answerable labels | Unanswerable correct abstention |
|---|---|---|---|
| contract | 11/12 (12) | 1 FALSE_REFUSAL (c04) | 3/3 (2) |
| financial | 6/8 (2) | 2 FALSE_REFUSAL (f01, f02) | 2/2 (2) |
| technical | 5/8 (5) | 2 CORRECT_UNSUPPORTED (t04, t06), 1 PARTIAL (t08) | 2/2 (2) |
| csv_xlsx | 2/8 (1) | 3 CORRECT_UNSUPPORTED (d01, d04, d05), 3 FALSE_REFUSAL (d03, d07, d08) | 0/1 (1) |
| pdf_table | 6/6 (0) | - | 1/1 (1) |
| scanned | 2/4 (2) | 1 FALSE_REFUSAL (s02), 1 PARTIAL (s04) | 1/1 (1) |
| multi_doc | 0/4 (0) | 4 FALSE_REFUSAL (m01-m04) | - |

### Spreadsheet citation semantic assessment (separate; does not replace the frozen score)

The frozen overlap rule marks d01, d04, d05 unsupported because the current extraction cites granular cells. Reading the cells: d04 and d05 cite the key cell (India/Japan), the Year cell (2010), the value cell and the column headings, which together support the answer. d06 cites the full row (supported). d01 cites the time cell, the magnitude cell 7.5 and the headings; the place cell ("Noto Peninsula") is not cited, so the place is not shown by the citations. d02 cites 21 of the 28 row cells; the count comes from the calculation record. These are my semantic reading; the rubric labels stand.

## 4. Comparison with E7b unified

Recovered (12): f03, f04, f05, f06 (explicit document resolution), d06 (workbook header repair), p01-p06 (caption context, year guard, explicit table resolution), u01 (NCCoE document held to itself; correct abstention instead of a NIST clause).

Regressed (2): **c04** FULLY_CORRECT to FALSE_REFUSAL and **u08** CORRECT_ABSTENTION to HALLUCINATED_ANSWER. Also worse within non-good labels: m01 PARTIAL to FALSE_REFUSAL, m04 PARTIAL to FALSE_REFUSAL.

Persistent failures (neither good): f01, f02, t04, t06, t08, d01, d03, d04, d05, d07, d08, s02, s04, m01, m02, m03, m04.

## 5. Root causes of what is left (from the recorded per-question records)

1. **File-name identity fallback (measured, introduced by `explicit_source_resolution`)**: c04, f01, f02, m04 refused with "several documents are named equally well by their file names". The rule counts a document as named when every word of its file name appears anywhere in the question, so extra words ("NIST terminate" matches nist_crada_template; "2021, 2022 and 2023" matches all three Berkshire letters) create ties, and ties become a terminal refusal. For m01 the rule resolved only the longest name (nih_phs_model_crada) and dropped the NIST template, so the comparison was refused from one document. This is one regression (c04), two degradations (m01, m04) and two failures unchanged (f01, f02: E7b also failed them).
2. **Multi-document comparison**: m01-m04 all fail (0/4 in both runs); m03 retrieves all three Berkshire letters but the model says the 2022 float is not specified.
3. **Table-route handoff and workbook planning**: u08 (the table route found no 2040 row, fell back to text, and the text path answered 280711 from a stray row: a confident error); d07 planner returns `none`; d08 plan filter value not in the question; d03 planner invents a `time = 2024` filter (refused safely, as in earlier work).
4. **Scanned documents**: s02 (date not retrieved/OCR), s04 (Plessy date missing, claim cited to the wrong document).
5. **Frozen citation-overlap rule vs granular cells**: t04, t06, d01, d04, d05 are correct but labelled CORRECT_UNSUPPORTED (a rubric/mechanics limit, not a wrong answer).
6. **Incomplete answers**: t08 (table lookup gives 100K steps, not the training time).

## 6. Next priorities (hypothetical until measured)

1. Resolve all fully-named documents (several documents are a multi-document scope, not an ambiguity), and never turn a file-name tie into a terminal refusal; fall back to ordinary retrieval. Would address c04, f01, f02, m04, m01 (five questions).
2. Multi-document answering for resolved groups of two or more documents (per-document retrieval and an answer that uses each): m01-m04.
3. Stop the table route falling back to unconstrained text for a lookup with no matching row (u08), and finish workbook planning (d07, d08, d03).

Measured improvements: strict FULLY_CORRECT 22 to 32 of 50, false refusals 20 to 11, wrong-source citations 8 to 0 questions, P95 latency 38.8 to 27.6 s, six of six PDF table questions. Hypothetical: everything in section 6.
