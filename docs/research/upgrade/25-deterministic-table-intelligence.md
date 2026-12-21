# E3: deterministic table intelligence

Branch `feat/table-intelligence`, from `a0e6705`. Not merged or pushed. **Experimental and off by default.**

## What it does

For a question about a table, code now does the lookup or calculation. The local model only proposes which operation to run.

```mermaid
flowchart TD
    A["Question<br/>within the selected documents"] --> B["Retrieved structured tables"]
    B --> C["Model proposes one operation<br/>no values, no code"]
    C --> D{"Plan valid and faithful<br/>to the question?"}
    D -- "no" --> F["Ordinary answer<br/>no claim of calculation"]
    D -- "yes" --> E{"Data reliable enough?"}
    E -- "no" --> G["Stated limitation<br/>no figure"]
    E -- "yes" --> H["Decimal calculation<br/>answer built by code, with citations"]
    classDef accent fill:#16A34A,stroke:#16A34A,color:#ffffff
    class H accent
```

## Using it

| Need | How |
|---|---|
| Have structured tables | `DOCKET_STRUCTURED_EVIDENCE=true` while ingesting, or build per document (E2) |
| Use it for questions | `DOCKET_TABLE_QUERY_ENABLED=true` |
| Run an operation from code | `TableEngine(session_factory, store).execute(plan, allowed_version_ids)` |

## Operation schema

One operation on one table. Unknown keys, wrong types and free text are rejected. There is no expression, code or SQL, and no field for a number to calculate with.

| Operation | Fields | Rule |
|---|---|---|
| `lookup` | `filters`, `columns` | Exactly one row |
| `filter` | `filters`, `columns` | Up to 50 rows |
| `count` | `filters`, optional `column` | With a column, rows that have a value; the rest are reported |
| `sum`, `average`, `min`, `max` | `column`, `filters` | Whole table must be reliable |
| `difference`, `compare` | `left`, `right` (each `filters`, `column`) | One row each, same unit |

Filter operators: `eq`, `ne`, `gt`, `gte`, `lt`, `lte`. At most 6 filters.

```json
{"table": "st_…", "operation": "sum", "column": "Amount (GBP)",
 "filters": [{"column": "Region", "op": "eq", "value": "North"}]}
```

Every result records the plan, filters, each operand (original text, number, unit, row and column ids, cell position, passage ids), the result, notes and the verification level.

## Safeguards

| Risk | Behaviour |
|---|---|
| Out of scope, revoked, superseded or purged document | The table does not exist for the engine |
| Duplicate or unknown column; two matching rows | Refused |
| Empty, `n/a`, merged cell | Missing, never zero; aggregates refused |
| Text that can be read two ways (`007`, `1.234,5`, a semicolon file's `1,250`) | Refused as malformed |
| Different or partly stated currency, scale or unit, from cells, headings, number formats, sheet notes or a currency column | Refused; nothing is converted |
| Adding percentages | Refused |
| Total or subtotal row in the selection | Refused; a filter can exclude it |
| Hidden rows, active filter, blank rows or records, ragged records, unknown headings | Aggregates refused |
| PDF row rejoined, rearranged by a repair, or under carried headings | Never verified: aggregates refused, lookups labelled inferred |
| PDF value differing from the page's text layer, or filed under the wrong column or line | Not verified or refused |
| Scanned PDF | Aggregates refused, lookups labelled unchecked |
| PDF text inside the table that no cell holds, or a table that may continue on a neighbouring page | Aggregates refused |
| DOCX tables | Not supported |

Verification levels: `verified` (spreadsheet or CSV values as stored; PDF values the page shows in the same place), `inferred`, `unchecked`.

## Question path

Applies to a first question (not a follow-up). The model sees file and sheet names, column names and a few sample values, at temperature 0 with thinking off.

| Check before accepting a plan | Example refused |
|---|---|
| Filter values appear in the question | An invented region |
| Numbers and listed values in the question are all used | A dropped condition |
| Comparison words match the operator | "under 100" planned as over |
| Average, highest, lowest, difference and negation words match | "lowest" planned as highest |
| A stated currency matches the result | Asked in USD, data in GBP |
| No other table in scope could equally be meant, unless named | Two files with the same columns |

A data problem produces a stated limitation. Anything unresolved falls back to the ordinary answer, and the record says no calculation was made. These checks cannot prove a plan right: a plan using the wrong column, with nothing in the wording to show it, passes.

## Test results

| Check | Result |
|---|---|
| New unit tests: engine on CSV and XLSX, invalid plans, integrity, question path | 115 passed |
| New integration tests: real PDFs through Docling, including garbled, scanned and tampered tables | 15 passed (and 1 from E2) |
| Focused regression, 97 unit test files including the above | 1,922 passed, 1 skipped |
| Lint (ruff error and pyflakes rules) | Clean on all new and changed files |
| Language model | Not used by any of these tests |

Engine tests use hand-written plans, with expected figures worked out by hand. They cover exact decimals, filters, every operation, missing values, malformed values, mixed currencies and units, a currency column, total rows, duplicate headings, ambiguous rows, merged cells, hidden rows, filtered sheets, blank-row gaps, semicolon files, unauthorized, superseded, revoked and purged documents, and 15 invalid plans including SQL and code strings.

## PDF safety check (before using any model)

The engine ran on 41 earlier generated PDFs with known table values (45 tables). Every total, count and sample row lookup was compared with the known values.

| Version | Verified totals | Verified counts | Verified lookups | Inferred lookups |
|---|---|---|---|---|
| First | 12 correct | 6 correct, **2 wrong** | 269 correct | 184 correct, 2 wrong (both labelled inferred) |
| After the fix | 0 accepted | 0 accepted | 269 correct | 184 correct, 2 wrong (labelled inferred) |

The 2 wrong counts were one printed table returned by the parser as several pieces, with other headings or column counts, so one piece passed for a whole table. Totals and counts are now refused whenever a table reaches a page edge and another table with the same sides, or running text, follows or precedes it.

**Consequence:** no total or count over a PDF table was accepted in this set. 35 of the 45 tables had every row read, but those that ran over several pages carry repaired or rejoined rows, and the single-page ones sit beside a neighbouring table. Only a clean single table that is not close to a page edge can be totalled (the integration tests have one). Spreadsheet and CSV totals are not affected.

## Evaluation: 22 questions, one run

Setting "default" is the current question path. Setting "table" turns on the new path. Same library, model (`qwen3:14b`, temperature 0.6, as in the app), and document selection. Questions and expected answers were fixed before any run; answers were graded by the AI assistant, not by a person. Synthetic and real results are separate and must not be added.

### Synthetic: 12 questions, 4 generated files (10 answerable, 2 that should be limited)

| Measure | Default | Table path |
|---|---|---|
| Plan correct | – | 12 of 12 |
| Calculation correct | – | 10 of 10 (and 2 correct limitations) |
| Answer correct end to end | 2 of 10 | **10 of 10** |
| Wrong or incomplete figure given | 3 | 0 |
| Declined although answerable | 5 | 0 |
| The 2 questions with missing or mixed-currency data | Declined, no reason | Declined, with the reason |
| Answers whose cited passages hold every value used | 2 of 5 answers | 7 of 10 answers |
| Median answer time, slowest | 11.1 s, 72.0 s | 1.0 s, 2.0 s |

The default's errors: a count of 12 (true 15), the highest order named only as "Record 2", a lowest salary of 35,000 (true 33,000). In the difference question the engine answered "first minus second" (-933.06); the question did not fix the sign. Citation gaps in the table path are totals over more than 20 passages (14 and 30 rows): the answer cites the first passages and says so; every value used is in the record. The count cites its 15 matching cells but not the order numbers.

### Real public data: 10 questions

Six verbatim questions from a public financial-report dataset (each table saved as a spreadsheet, so not the original pages) and four questions about tables in three public contracts (PDF). Each question was asked with its document selected.

| Measure | Default | Table path |
|---|---|---|
| Plan correct | – | 6 of 10 (1 "none", 3 wrong) |
| Calculations carried out | – | 3, all correct and verified or flagged |
| Answer correct end to end | 7 of 10 | 7 of 10 |
| Incorrect refusals | 2 | 3 |
| Median answer time, slowest | 8.5 s, 41.1 s | 4.8 s, 29.7 s |

| Question | Default | Table path |
|---|---|---|
| Royalty for a subscriber band (contract) | Correct | **Calculated**, verified, correct |
| Highest royalty (contract) | Correct | **Calculated**, verified, correct |
| Initial communication time (contract) | Correct | **Calculated**, correct, marked "not checked against the page" |
| Section page in a table of contents (contract) | Correct | Limitation: two columns share the heading SECTION. **Incorrect refusal** |
| Net change in tax benefits | Correct | Plan right but rejected by the question check; ordinary path correct |
| Change in shareholders' equity | Correct | Plan right but rejected (garbled apostrophe); ordinary path correct |
| Ending balance excluding accretion | Correct | Wrong plan (table has no heading row), caught; ordinary path correct |
| Maximum of a row across years | Lists both values, never names the maximum | Wrong plan (row maximum is not supported), refused as a limitation. **Incorrect refusal** |
| Sum of a row across years | Declined | Wrong plan caught; ordinary path answered correctly (same code as the default, so this is sampling variation) |
| "Total operating expenses" (needs net sales minus operating profit) | Declined | Declined (no supported operation) |

### Reading the results

- On spreadsheets and CSV the engine was right wherever it ran, and the default model was often wrong or declined. This is the intended gain.
- On real data the new path added no correct answers and 1 extra incorrect refusal. It computed only where the table was a simple column with headings.
- No wrong figure came from the engine, but it produced one misleading refusal message (a wrong plan blamed the data).
- Two of four plan-check rejections were of correct plans, because the cell text does not appear in the question. Both fell back harmlessly.
- 22 questions, one run, AI grading and a sampled model: this does not measure overall Docket accuracy.

## Changed files (paths under `backend/src/docket/`)

| File | Change |
|---|---|
| `services/tables/` (`plan`, `engine`, `units`, `integrity`, `question`, `query`, `answer`, `errors`) | New |
| `services/query/service.py` | Flagged path in `ask`; new `table_query` result field |
| `prompts/query.py` | Planner prompt |
| `core/config.py` | `table_query_*` settings |
| Tests | Three unit files, two integration files |

Evidence (outside the repository): `local-archive/e3-table-intelligence-2026-12-02/` holds the questions, raw answers, grading, scripts and PDF safety results.

## Remaining limitations

| Area | Limitation |
|---|---|
| PDF tables | Totals and counts are refused for any multi-page table and for any table near a page edge with something beside it. Scanned and garbled tables can only be looked up, and are labelled |
| Row-wise operations | Sums, averages and extremes run down a column only, not across a row (common in financial tables) |
| Headings | A table whose first row is data, or whose heading is repeated across columns, cannot be used |
| Plan checks | They catch visible mismatches, not a plausible wrong column, and they reject some correct plans |
| Unit checks | Based on stated text; they cannot know that a column of unstated numbers is in thousands |
| Formats | PDF, XLSX and CSV only. DOCX tables not supported |
| Scope | First questions only (not follow-ups). Candidate tables come from the ordinary search's results |
| Cost | Every structured record in scope is read per question to look for a rival table |
| Evaluation | 22 questions, one run, AI-graded; real tables are mostly converted data, not original pages |
