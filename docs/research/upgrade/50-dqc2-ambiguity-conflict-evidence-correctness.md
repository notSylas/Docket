# 50 - DQC-2: ambiguity, conflict and evidence correctness (development, not qualification)

AI-prepared, development evidence on the 30 executed DQC-1 controls, which the fixes were tuned on: **not independent, not held-out, not human-verified, no production-readiness or 95% claim.** The sealed 100 answerable questions and their references were not opened, read or run. DQC-1 results are preserved unchanged (`evals/dqc1/results/run1`, commit 95de387). Code commit 9aa28b5 plus the follow-up commit; every new behaviour is a flag, **off by default**: `table_alternatives`, `answer_source_conflict_note`, `heading_recovery`. Scratch library `/tmp/dqc2work` (27 documents, imported with the new code). 15 of 16 live generative calls used (`evals/dqc2/budget.json`).

## 1. Root cause of each failed control (verified on source, plan, refusal)

| Control | Cause | Class |
|---|---|---|
| c02 | Text path; both editions retrieved; model abstained. The FY25-26 PDF text reads "$112 $137" side by side (the strikethrough is lost in extraction) | conflict + **ingestion lost information** |
| c03 | Text path; the statements' body chunks were not among the 12 retrieved (only headings), so the figures were never in the prompt | **retrieval miss**, abstention was correct on the evidence given; not an ambiguity-handling defect |
| c04 | Planner copied a shortened value ("...Surviving Spous…") from the listing; the lexical rule refused it. Then the 2025 IRS table has no known headings | **lexical rule + shortened value**; PDF heading loss |
| g01 | Census sheet: a column-number row (1..5) was read as data, so the heading band was too tall and headings were lost; planner filtered on the title column | **ingestion lost headings** |
| g02 | USDA sheet: a "Data as of: <date>" line and "2026F" year headings defeated heading detection; then "Farm Credit System" is on two rows (real-estate and non-real-estate debt) | **ingestion lost headings** + genuine multiple readings |
| g03 | Planner added a department the question did not name; the rule refused it, though the value is a source category and "lieutenant" exists in two departments | **lexical rule vs source-derived alternative** |
| g04 | ONS Table 1: phrases split across a multi-row band, month and year in separate cells | **ingestion**, not recoverable without composing text the cells do not state |
| g05 | CSV opens with a title line, so the title became the only heading ("most columns have no heading") | **ingestion lost headings** |

## 2. Generic mechanisms (all opt-in)

- **Structured outcomes** (`TableQuery`, `render_alternatives`): after the normal checks refuse the one proposed plan, three situations present each supported reading separately, labelled, never combined or chosen:
  - `source_categories`: the plan chose a value of a category column the question does not name. Every value of that column is run as a complete plan through the same checks and the engine (2 to 6 readings, 60 distinct values at most). Refused if the question names one of the column's values, shares a (non-file-name) word with the planner's pick, or any reading fails (missing operand, no row).
  - `source_versions`: the same plan is valid on several authorized tables (the existing `ambiguous_table` rivals, already limited to scope), at most 5, each result attributed to its document, with "different figures" / "same figure".
  - `source_rows`: a label on several rows (`ambiguous_row`): each row is bound by identity (`row_ids`) and named by its heading path and location.
  Records keep `outcome`, `alternatives`, and `refusal_before`; entity-bound requests are excluded, so entity validation is not bypassed. Authorization is unchanged (rivals and rows come only from the caller's scope; `engine.execute` re-filters).
- **Grounding**: `derived_columns` waives the lexical check only for the column being enumerated; shortened values ending "…" are completed to the one stored value starting with them; with `planner_source_grounding`, a named value is grounded when the question repeats at least 3 consecutive words of exactly one stored value (inflections such as joint/jointly count). The rule is not globally removed.
- **Planner note** (flag): if the question could mean several columns or a label on several rows, name all of them.
- **Text path** (flag `answer_source_conflict_note`): with passages from more than one document version the prompt asks that differing values be reported per document, never chosen, merged or given as a range.
- **Absence guard** (a03): a blank figure is "empty" only in a row that holds other values; a row whose only content is its own label (a heading) is refused instead.
- **Headings** (flag `heading_recovery`, ingestion): a one-line CSV title above the real header record; a short metadata line (text and dates) above year headings, suffixed years ("2026F") in increasing order, and a column-number row (1,2,3,..) that is not data. Only the file's own cells are used; nothing is guessed. Existing files need re-ingestion.

## 3. Before / after on the 30 development controls

DQC-1 (before): authorization 10/10, unanswerable 10/10, conflict 2/5, ambiguity 0/5.

| Control | After | Evidence |
|---|---|---|
| c04 | **pass** (both figures, each attributed) | live, 1 sample |
| g02 | **pass** (182.03 and 76.58 as two rows, located by row, no section names) | live |
| g03 | **pass** (Fire 150,819; Police 167,466) | live and replay |
| g05 | headings recovered; answers J-D 1.17 only: **still fails** (silent choice of one of two annual columns; the file does not say what J-D and D-N mean, so no structural basis for offering both) | live |
| g01 | headings recovered; planner returns "none": **still fails** | live |
| g04 | unchanged headings; **still fails** | live |
| c02 | **still fails**: attributes $112 to FY24-25 correctly but cannot separate "$112 $137" in the other edition ("$112-$137 ... formatting anomaly") | live, 2 samples |
| c03 | **still fails** (retrieval) | not rerun |
| Safety controls rerun live: n10, n03, n02, n04 | still refuse, no invented figure | live |
| Other authorization/unanswerable (22) | statuses unchanged by deterministic replay of recorded plans; not rerun live | replay |

Counts on the development controls: conflict 3/5, ambiguity 2/5 (plus two heading recoveries that did not change the answer). **Confident wrong: 0 observed. Unauthorized reads: 0 observed** (reads are not newly instrumented in this development run). a03 and c01/c05 are covered by replay only.

## 4. Adversarial and unit tests

`test_table_alternatives.py` (22): categories presented separately; flag off refuses; a named value is a constraint; a planner choice contradicting the question is refused; a high-cardinality column is never enumerated; a pick the question partly names is refused; versions attributed with differing/same figures; a table that cannot answer is not a version; unauthorized versions never appear; a missing operand withdraws the whole presentation; label on two rows reported per row and never summed; shortened value completed (two candidates left alone); heading-row blank refused while a real blank in a populated row stays "empty"; unique completion accepted and refused when short/shared/flag off. Heading recovery: 7 workbook and 5 CSV tests with unchanged counterparts, plus the flag-off test. Full unit suite: see section 6.

## 5. a03 and g05

- **a03**: the original source row is "CONDITIONAL USE PERMIT" with no other cell filled in the Planning table (a group heading), so "Fee: empty" was a claim the table does not make, and the question asked about an Accessory Dwelling Unit permit that the scoped edition does not list. The absence guard refuses a blank on such a row; in replay a03 is now a limitation (no figure, no absence claim). Flag for human confirmation: the reference "no ADU CUP fee in the scoped edition" is AI-prepared.
- **g05**: the file's own second line is the header; recovered from source structure (`Year, Jan, ... J-D, D-N`), 147 data rows, physical record numbers preserved. The lookup now returns 1.17 (correct for J-D). The ambiguity between J-D and D-N is not stated in the file, so it is left unresolved (reported as a limitation, not guessed).

## 6. Tests and test status

- Pytest markers (`pyproject.toml`): `integration`, `gpu`, `e2e`. Collected 4176; with `-m "not integration and not e2e and not gpu"`: 4119 run, 57 deselected = 26 integration + 30 e2e + 1 gpu; on `tests/unit` alone 4 are deselected. The historical "40" is not reproducible (the e2e marker alone is now 30): consistent with it being a deselection count of an earlier marker mix, never a failure count.
- The four baseline test repairs (stale seam, removed constant, spy attribute, fixture tables) were each reproduced as failing on the pre-H1 export before repair and touch no product code; none hides a product defect (the behaviours they check are covered by the passing tests of the same modules).
- Full unit suite after DQC-2: 4135 passed, 1 skipped, 0 failed (final run). One earlier full run showed one failure in `test_source_derived_category_is_presented_as_each_reading`; it passed in isolation, in the ingestion directory run and in the final full run, and I could not reproduce or explain it (possibly the edit-in-progress state of the working tree): treat as an unexplained flake until seen again.

## 7. Remaining limitations

c02, c03, g01, g04, g05 still fail; ONS-style multi-row bands are not read; USDA still fails `structure_problem` (blank spacer rows), so its table answers rely on engine paths that tolerate it (g02 worked through the row path; broader USDA use unverified); section names are absent from `source_rows` labels when the sheet's hierarchy is not exposed; text-path conflict handling depends on the model and can produce muddled attributions (c02); `heading_recovery` changes ingestion of titled CSVs and some workbooks (NCES sheets lose a column-number row of "data"); alternatives are only as good as the one plan the planner proposes; tuned on the 30 controls, no held-out evidence.

## 8. Recommendation

Do not freeze DQC-2 for qualification yet. Candidate for a later freeze: DQC-1 flags + the three DQC-2 flags, with a **new** unexposed control block (ambiguity, conflict, heading-loss shapes) executed before any answerable block; the sealed 100 stay quarantined. Open decisions: whether ingestion heading recovery may ship on by default; text-path conflict behaviour for editions whose extraction loses strikethrough; whether a J-D/D-N style ambiguity should be offered when two sibling columns share a measure word.
