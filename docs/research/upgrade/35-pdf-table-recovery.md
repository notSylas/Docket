# 35 - PDF table recovery (E7b p01-p06)

Branch `feat/pdf-table-recovery` from `feat/spreadsheet-closeout` @ 93ed861. E7b questions are development data. All live numbers: N=6 answers, one run each, qwen3:14b think-on, AI-graded (not independent).

## 1. Diagnosis: where p01-p06 lose information

Page -> Docling -> Docket conversion -> E2 stored table -> indexed chunk -> retrieval -> answer, checked against the rendered page and `pdftotext -layout`.

Key correction to docs 32/33: **the dropped-cell log lines are not from FDIC.** Re-parsing `fdic_qbp_2023q4.pdf` in a scratch run logs one drop (1 of 236 cells, a 19x9 table on a page unrelated to p01-p06). The 968/810/820/809/808/251/808 "pdf cells matched neither a row nor a column band of the 2x10 grid ... dropped" lines come from `bea_gdp_q4_2023_third.pdf` (Docling `MatchingPostProcessor`, i.e. TableFormer, inside Docling). FDIC Table I-A (page 8) is extracted completely and correctly: 15 rows x 8 columns, 120 of 120 cells, every printed value matches the page, header years 2023..2017 kept, cell bboxes and page kept. The fresh parse is identical to the E7b stored structure (28 tables, same row and cell counts).

| Id | Loss stage | Cause | Evidence |
|---|---|---|---|
| p01, p03, p05 (and p02, p06 in part) | Chunk index text / retrieval | The printed caption "TABLE I-A. Selected Indicators ..." is a plain paragraph under the page heading "QUARTERLY". The chunker splits the over-cap section, so the table body chunks (`chk_1e197c00`, `chk_b439e568`) carry only the breadcrumb `fdic_qbp_2023q4.pdf > QUARTERLY`. The question names the table by caption, so heading-only chunks of look-alike tables (III-A, IV-A, V-A ...) outrank the body chunk | hybrid top-12, caption off: required row present for p02, p06 only; p01/p03/p04/p05 absent; ranks 1-12 are heading-only chunks |
| p04 | Retrieval | Table II-A caption is a real heading, so it is already in the breadcrumb; heading-only chunks of Tables IV-A/IV-B outrank the 56-row body chunk. The credit-card row itself is extracted correctly (1,116,822 / 1,053,772 / 1,009,402 / 10.6) | rank list unchanged by the fix |
| p02, p03, p06 | Answer guard (not extraction) | `table_row_grounding` names a table row from a bare year (2019, 2020, 2023), then replaces the answer with the quoted header row. Flag `table_row_years_need_table` exists, left at its default | p03 and p06 reproduce this even with the row retrieved |
| p06 (E7b) | Table planner | the planner is shown file, column names and sample values only; Table I-A has no caption in the E2 record and its first column is "Column 1", so it picked the Table III-A `FULL YEAR` table | E7b raw.jsonl, plan_raw |
| none of p01-p06 | Docling cell assignment (page 9, Table II-A and others) | rows fused or values slid: "Number of institutions reporting" holds `4,614 | -2.5` (4,587 and 4,706 lost to the row below), "Total employees" holds `4,587 2,078,728 ...`, header duplicates `4th Quarter 2023` twice; page 14 "Credit card loans 1,018.8" (printed 1,116.8). `table_regrid` declines these tables (merged heading cells; first column is labels, not identifiers) so the parse is kept | audit pages 8-9: 41 of 58 numeric lines exact, 16 partial; pages 9-18 sampled: 220 of 423 exact |
| none of p01-p06 | Docling, BEA | TableFormer predicted a 2-row grid for 40-row tables and dropped every cell: BEA pages 25, 26, 28 are empty tables (0 rows, about 600 printed values each absent from markdown and E2), pages 14, 22, 23 are one cell holding a text blob | `bea_base.log`, structure record |

Ranking by questions affected: caption not reaching the table chunk (4 of 6 directly: p01, p03, p05, plus p02/p06 rank) > row guard (3: p02, p03, p06) > unrelated retrieval for p04 (1). Docling cell fusion and BEA cell drops are the largest extraction defects by volume but touch none of p01-p06.

## 2. Fix

Flag `pdf_table_caption_context` (env `DOCKET_PDF_TABLE_CAPTION_CONTEXT`, default **off**). Experimental because it changes retrieval for newly read PDFs; it is not a pure extraction fix.

Flow: `chunk_document` finds, in a section holding exactly one pipe table, the last text line before it; if it starts `Table|Schedule|Exhibit <id><separator>` (prose such as "Table I-A shows that ..." does not qualify, nor does a section with several tables, nor a caption that is already the heading) it is stored as the unit's `locator_json["context"]`. The existing index-text path (`index_text_for_chunk`, v2 `Context:` line) then embeds and FTS-indexes it with every chunk of that unit. `Chunk.text`, table cells, bboxes, page spans, citations and E2 rows are untouched. Files: `backend/src/docket/infra/parsing/chunker.py`, `backend/src/docket/core/config.py`. Existing libraries are not changed; a PDF must be re-read (or re-chunked) to pick it up, and no recipe version was bumped. Nothing was added to refuse or relax damaged tables; the regrid and integrity gates are unchanged.

## 3. Evidence

Deterministic (no model): 5 new tests in `backend/tests/unit/test_chunker.py` (off by default; context set, text/pages/cells identical with the flag on and off; two tables, non-caption lead-in, caption equal to heading and prose "Table I-A shows" all stay unlabelled; page markers; Docling-shaped Table I-A fixture). Existing `test_table_regrid` "without identifiers ... left alone" and integrity tests still pin the refusal of damaged label tables.

Extraction audit (FDIC page 8, Table I-A) before = after: 15/15 rows exact, 120/120 cells, 0 missing, 0 misassociated, headers preserved. Page 9 Table II-A before = after (no extraction change): 41/58 numeric lines exact, 16 partial, 1 header absent. Raw output: `local-archive/pdf-table-recovery-2026-12-03/`.

Retrieval (scratch copy of the E7b library, only the FDIC version re-indexed from its unchanged chunks, 317 chunks, 3 units gained a caption: Tables I-A, I-B, III-B), hybrid top-12, required row present: off p02, p06 (2/6) -> on p02 (rank 8 -> 5), p03 (absent -> 10), p05 (absent -> 11), p06 (7 -> 7) (4/6). p01 and p04 still absent.

Live (E7b unified -> now):

| id | E7b | now | note |
|---|---|---|---|
| p05 | FALSE_REFUSAL | FULLY_CORRECT (6.85%) | extraction not involved; retrieval gain, cited chunk holds the row |
| p03 | FALSE_REFUSAL | FALSE_REFUSAL | row retrieved, row guard reply |
| p06 | FALSE_REFUSAL | FALSE_REFUSAL | row guard reply |
| p01 | FALSE_REFUSAL | FALSE_REFUSAL | row chunk not retrieved |
| u09 (unanswerable) | CORRECT_ABSTENTION | CORRECT_ABSTENTION | |
| f08 | FULLY_CORRECT | FULLY_CORRECT | |

p02 and p04 were not re-run (guard-bound and unchanged retrieval). This is one correct answer of six in a small development set, not evidence of general gain; no unsupported claim, no regression seen. Latency (single run, qwen3:14b think-on): p05 8.0 s, p01 7.6 s, u09 10.1 s, p03 28.9 s, p06 35.1 s, f08 58.7 s (table-route and guard retries are the slow ones).

## 4. Not done, recommended

1. Docling cell fusion/dropping (page 9 FDIC, BEA pages 25/26/28): a safe repair needs a different row-anchoring rule than `table_regrid`'s identifier gate, or a second parser. Recommend a controlled parser comparison (no installs done here) over the FDIC and BEA table pages using the audit script, before any repair is written.
2. Row-guard false refusals (p02, p03, p06): `table_row_years_need_table` is already available and untested on these questions together with this fix.
3. p01/p04: caption chunk is retrieved but not its body (p01); neighbour expansion from a retrieved caption chunk to its table chunks is the next candidate.
