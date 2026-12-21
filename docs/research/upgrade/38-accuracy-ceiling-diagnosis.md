# 38 - Accuracy ceiling and architecture diagnosis

Diagnosis only. No production code, flag, dependency, model, parser or corpus was changed. Base: `b7c7968`, branch `feat/pdf-table-recovery`. Data: the final-qualification set (now **development data**, not a test set). Artifacts: `local-archive/accuracy-diagnosis-2026-12-04/` (scripts, oracle-plan log, oracle-evidence and replay outputs; git-excluded). The consolidation stash is untouched.
All grades are AI-assisted and provisional; every model number below is a single sample at T 0.6 unless stated.

## 1. What was measured

| Test | Method | Calls |
|---|---|---|
| Original audit | recorded answers, table-query records, retrieval traces (30 questions) | 0 |
| Stored data | scratch re-import of the 3 table documents (CSV, XLSX, PDF), stored tables inspected cell by cell against the source files | 0 (embedding only) |
| Oracle plan | hand-written typed plan per numeric question, fed through the real parse, `check_plan`, `check_only_table`, `execute`, `check_result`, with no LLM and no change to the validator | 0 |
| Oracle evidence | qwen3:14b, think on, T 0.6, production system prompt, original passages/cells plus file name; no answer, result or rubric | 10 (7 failures, 3 controls) |
| Distractor replay | q18 with the 12 chunks the run really retrieved, same prompt shape | 2 |
| Alternative model | not triggered: Qwen passed every oracle-evidence case | 0 |
| **Total generation calls** | | **12 of 16** |

## 2. Finding that corrects doc 37

**No question in the final run was answered by the deterministic engine.** All 8 numeric table-route questions (q13-q20) ended in `status: fallback` and were answered by the text path. q16, q19 and q20, which doc 37 lists as "correct, deterministic", were correct text answers (no "Computed by Docket" line), and the 6/6 correct abstentions include two (q28, q29) that passed through the same broken plan check. The "deterministic 3/3" statements in doc 37 sections 3, 5 and 6 should read "text-path 3/8". Doc 37 itself is not edited here.

## 3. Diagnostic matrix

Failed answerable questions first (7), then the numeric questions that were correct only by the text path (3).

| Question | Original failure | Correct evidence available | Oracle-evidence (Qwen) | Oracle-plan | Root cause (earliest verified) | Recommended correction |
|---|---|---|---|---|---|---|
| q13 sector of Abbott (S&P 500 CSV) | false refusal | yes, stored row and cells correct | correct | validator **refuses** ("500"); engine alone returns Health Care with 4 cell citations | **Plan validation**: any digit token must appear in a filter or a whole-word file/column name; "S&P 500" is a dataset name (file stem is `sp500`) | grounding rule that separates identifiers from constraints (section 5) |
| q14 date 3M added | false refusal | yes | correct | validator refuses ("500"); engine returns 1957-03-04, cited | same | same |
| q15 count of IT companies | confident wrong (12 for 76) | yes | correct (76, from the 76 matching rows) | validator refuses ("500"); engine returns **76**, 21 cited cells | same, then **unsafe fallback**: text path counted the 12 retrieved one-cell chunks | validator fix plus numeric-fallback policy |
| q17 Texas 2023 minus 2020 | confident wrong (884,389 for 1,268,940) | yes (cells F53, C53 correct) | correct (1,268,940) | validator refuses; engine refuses `ambiguous_column` | **Extraction**: the XLSX header row was taken as the sheet caption in row 1, so all 6 columns are named by the same long caption; the planner then invented a filter on that text | header detection for caption/title rows and merged two-row headers |
| q18 PCE ex food and energy, Oct, one year | confident wrong (3.3 for 3.4) | yes; right chunk was retrieved at rank 1 | correct (3.4) | validator refuses ("percent change" read as a calculation); engine refuses `ambiguous_row` (2 rows share the label) | **Structure**: row labels repeat across blocks and the sub-header "Percent change from month one year ago" is stored as a data row, so the block cannot be addressed. Then **model reasoning on 12 near-identical table chunks**: replay with the real evidence gave 3.4 once and 3.3 once (same wrong chunk as the run) | structure: section label as row parent and sub-header as header; fewer, better chunks |
| q22 compare Jan and Mar 2024 FOMC | false refusal, 28 s | yes | correct (3.7 and 3.9, both cited) | n/a | **Document identity**: "January 2024" and "March 2024" are not file-name words; scope found no documents, retrieved 0 chunks, the agent gave up | resolve documents by date/title metadata |
| q23 titles of RFC 8259 and 3986 | partial ("URI Generic Syntax") | yes (first page) | correct (full title) | n/a | **Retrieval**: the front chunk of RFC 3986 was not retrieved; the 60 repeated running headers "RFC 3986 URI Generic Syntax" were, and the model quoted one | title/metadata chunk for "title of" questions |
| q16 Texas 2023 population | correct (text path) | yes | correct | validator refuses ('1' of "July 1"); engine `ambiguous_column` | same header defect as q17 | same as q17 |
| q19 DPI chained, Oct | correct (text path) | yes | correct | validator refuses ("percent change"); engine `ambiguous_row` (2 rows labelled "Chained (2017) dollars") | same structure defect as q18 | same as q18 |
| q20 PCE, Nov, monthly | correct (text path) | yes | not run; same table as q19 | validator refuses; engine `ambiguous_row` | same | same |

Oracle-plan detail for the CSV: the stored table (503 rows, 8 named columns) is correct, and the three oracle plans executed to the right values with citations to the answer cell, the key cell and the header cells. For XLSX the cells are correct (row 53: 29145459, 29234361, 29561286, 30029848, 30503301 against the source) but the column semantics are lost. For the PDF the cell values are correct but row addressing is not unique.

Validator specifics, from the code: `check_plan` collects every digit-bearing token of the question and refuses unless each is in a filter value or is a whole word of the file name, sheet or column names. It cannot tell an identifier ("S&P 500", "3M", "July 1, 2023") from a constraint ("more than 500"). `_UNSUPPORTED_RE` refuses any question containing "percent change" or "percentage of", which also matches questions that quote a column heading. The filter-value check is doing real work: it correctly stopped the invented value "SPOT" in q28 and should be kept.

## 4. Measured ceilings (explicit denominators, development data)

| Measure | Result |
|---|---|
| Qwen3:14b with correct source evidence, failed answerable questions | **7/7** |
| Same, previously correct controls | **3/3** (10/10 overall) |
| Qwen on the real 12-chunk evidence, q18 | 1/2 (original run also wrong; noise plus distractors) |
| Correct typed plan accepted by the validator | **0/8** numeric questions (q13-q20) |
| Correct plan, engine alone, correct value with citations | **3/8** (all CSV); 5/8 refused by the engine as ambiguous (XLSX 2, PDF 3) |
| Engine refusals that were wrong answers | **0** (it refused rather than guessing) |
| Stored cell values correct | 8/8 questions; addressing sufficient 3/8 |
| Production path, numeric questions | deterministic 0/8; text fallback 3/8 correct |
| Whole set under the upper bound if every diagnosed cause is fixed | 24/24 for these questions only; an upper bound on data already seen, **not a forecast** |

Latency, same question q18: 6.7 s with the one correct passage, 37 and 49 s with the 12 retrieved chunks, 40 s in the run. Oracle calls on short evidence took 4-10 s (q15, 76 rows, 20 s). Single samples, but the size of the gap says that evidence volume drives latency as well as errors.

95% is not claimed. 24 answerable questions cannot support it (23/24 is the minimum for 95% and the interval is wide), and these questions have now been used for diagnosis.

## 5. Verdicts

**Qwen3:14b: remains a suitable candidate.** With correct evidence it was 10/10 including a two-number subtraction and a 76-row count. Its failures come from what it was given (wrong chunk, no chunk, 12 near-duplicate tables) and from fallback, not from reasoning capacity. Its weak point is noisy evidence at T 0.6, so it should see less. No alternative model comparison was warranted; none is recommended.

**The deterministic engine: remains suitable.** It returned the right value with citations whenever the table had addressable columns and rows, and refused otherwise. The defects are upstream (structure) and in front of it (validator, fallback).

## 6. Consolidated implementation plan: one table-evidence path, three repairs

The dominant cause is the numeric table path: 5 of the 7 failures (q13, q14, q15, q17, q18) and 3 correct-by-luck answers. The other two failures are one identity gap (q22) and one retrieval gap (q23). None needs a new flag, parser or model. All changes are to existing modules.

```mermaid
flowchart TB
  A[Question] --> B[Plan proposed from the table schema]
  B --> C[Grounding check: values from the question, numbers judged by role]
  C -->|accepted| D[Deterministic execution with cell citations]
  C -->|refused or ambiguous| E[Numeric question: abstain or flag as unverified]
  D --> F[Answer]
  E --> F
  G[Structure repair: real header row, section labels as row parents] --> B
```

1. **Structure (extraction), first.** In the existing XLSX reader skip caption and title rows and build headers from merged multi-row header bands; in the existing PDF table repair keep the section label as the row's parent and treat a repeated sub-header row ("Percent change from month one year ago") as a header, so a row is unique and a column carries its measure. Acceptance: the stored tables for q16-q20 let the oracle plans execute (currently 3/8).
2. **Plan grounding, replacing the digit rule in place.** Keep "every filter value must come from the question". Replace "every digit token must be used" with a role test: a number must be covered only when a comparator word governs it or it is a filter value; names and periods ("S&P 500", "July 1, 2023", "3M") are matched against file stem, sheet and column text, with digits inside identifiers compared as substrings. Stop treating a question that merely quotes a heading ("percent change from the preceding month") as an unsupported calculation. Acceptance: all 8 oracle plans pass; the SPOT-style invented filter is still refused.
3. **Numeric fallback policy (the B1 blocker).** When a numeric or count question reaches the table route and no plan executes, do not answer from text as if verified. Either retry the plan once with the refusal reason, or answer from the cited text with a visible "not verified by a table calculation" marker, or abstain. One rule, one place. This turns the three confident wrong answers into flagged or correct ones even if repairs 1-2 miss a case.
4. **Retrieval and identity, small.** For "title of" and similar metadata questions include the document's first chunk; let document resolution use dates and titles already in the document layer (q22). Evidence budget: prefer few precise chunks, since q18 shows 12 near-duplicates are both slower and less accurate.

Trade-offs. Deterministic answers skip answer generation, which is 95.5% of latency, so table questions should fall from roughly 15-40 s to the plan call plus execution (about 1-2 s plan, execution not timed here). Structure repairs add ingest time and risk regressions on other layouts, so they need the unit and integration table suites, which were not run here. A stricter fallback policy trades some currently lucky text answers (q16, q19, q20) for explicit flags until repair 1 lands. Simple-question latency (10.4 s against 5 s) is not fixed by this plan; the replay suggests smaller, more precise evidence may help, but that is a single sample and needs measuring.

## 7. Decision

- **GO** for the single plan above (structure, grounding, fallback policy, small retrieval/identity change), implemented against this development set plus the existing unit and integration suites, then judged on a **new** independent question set. It targets measured causes and removes the overlap of heuristics rather than adding to it.
- **NO-GO** on further question-by-question recovery flags, on a model change or model routing, and on any release or 95% claim from this sample.
- Not run here, and needed before any release statement: the existing table, identity and retrieval suites after the changes; per-question generation-call logging; a repeat-sample measure of noise.
