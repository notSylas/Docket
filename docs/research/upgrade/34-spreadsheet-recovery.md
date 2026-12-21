# 34 - Spreadsheet intelligence recovery (development data; AI-graded; N<=8, single run)

Branch feat/spreadsheet-recovery, commits 507fd0f and 488ad32 (src + tests only). E7b questions are DEVELOPMENT data here.

## Diagnosis (E7b unified arm; recorded data local-archive/e7-qualification-runs/e7b-2026-12-02/)
| id | cause | evidence |
|---|---|---|
| d06 | workbook header row = sheet title row (A1); real headings (rows 5-6, merged group + sub heading) stored as data rows | stored table columns "New Privately-Owned Housi...", "Column B".. ; plan asked "Column B"; refused "most columns have no heading" |
| d07, d08 | same header-row cause, plus: the period is "January . . . ." with the year on a separate section row; repeated heading band (rows 33-34, merged) inside the data | still unrecoverable after the header fix |
| d04, d05 | question names data by kind ("the population CSV"), no operation word: routed text; 17k/14k single-row chunks, passage not retrieved | route "text", "no document, clause or table signal"; "I don't know" |
| d03 | routed text (no op word, "deepest" not in table vocabulary); text path states 607 | confident error |
| d01 | max result labelled only by first column (time); the description column (place) not carried | answer lacked event name |
| d02 | correct (count) | - |

Extraction audit (cell by cell, local-archive/spreadsheet-recovery-2026-12-03/extraction_audit.txt): the three CSVs are exact (headers, 28/17460/14811 rows, 0 differing cells). XLSX cell values were exact in all sheets (0 mismatches), but header detection was wrong in all 9 sheets of the two workbooks.

Causes ranked by questions affected: header row = title row (3: d06-d08); question names tabular data by kind/name words, no operation word (3: d03-d05); aggregate result lacks entity column (1: d01); sectioned period labels / repeated heading bands (2: d07, d08); planner invents a filter from a year in the question (1: d03, new finding).

## Fix
- infra/parsing/structure_tabular.py: heading band detection when the first row is only a title: one all-text band of at most 3 rows directly above the first numeric rows, merged group cells read from their anchors, names "Group / Sub" with per-column provenance (extracted / normalized / inferred, source cells); title, caption and footnote lines kept as preamble/notes_below, never as rows; refuses (old reading kept) on duplicate headings, numbers in caption lines, taller bands, data under a column with no heading. Unflagged (extraction bug fix): such sheets could only be refused or mislabelled before; ordinary sheets read identically (tested). BUILDER_VERSION 2; existing records change only when rebuilt.
- Flag spreadsheet_recovery_enabled (default off): tabular-noun and file-name-word routing to the table path with name hints; hints break the ambiguous_table tie only when name words select one file; description column in min/max labels; superlatives such as "deepest" count as highest.

## Results
See the report returned to the requester (verification table). Remaining: d07/d08 (sectioned period labels, repeated merged heading bands), d03 (planner filter), PDF out of scope.

## Closeout (branch feat/spreadsheet-closeout; N=5, single run, development data, AI-graded)
- d03 root cause: the question says "the 2024 catalogue"; the planner turned the year in the dataset's name (file usgs_eq_2024_m5.csv) into `time eq 2024`. The value IS in the question, so the existing check_plan filter-support check passes; no `time` cell equals "2024"; engine raised no_matching_row, which was a fallback to the text path (607, confident error). Same plan recorded at temperature 0 in the live rerun.
- Fix (flag spreadsheet_recovery_enabled): in TableQuery, no_matching_row on sum/average/min/max/difference/compare with filters becomes limitation `unsupported_filter` (terminal refusal, no text fallback). Lookup/filter/count and all other fallbacks (r09 ambiguous PDF heading) unchanged. Not a silent filter drop.
- Live (current code, qwen3:14b think-on, candidate config): d01 correct incl. event name; d04 correct; d05 correct; d02 28 correct; d03 refused (safe, answer not given). Data: local-archive/spreadsheet-closeout-2026-12-03/.
