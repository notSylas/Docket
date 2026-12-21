# E2: structured evidence foundation

Branch `feat/structured-evidence`, commit `a0e6705`, from `5ba9bd3`. Not merged or pushed. **Experimental, off by default, not used by question answering.**

## What it does

Docket already parses sections, clauses and tables, then keeps only flat text passages. It can now also keep the structure, and return a whole clause or a table row with its headings, cited with the existing passages.

```mermaid
flowchart TD
    A["File<br/>PDF, DOCX, XLSX, CSV"] --> B["Parser<br/>reads structure and text"]
    B --> C["Text passages<br/>unchanged: search and citations"]
    B --> D["Structured record<br/>sections, clauses, tables, rows"]
    D -- "refers to" --> C
    D --> E["Lookup within allowed documents<br/>by clause number, title or column value"]
    E --> F["Whole clause or row<br/>with existing citations"]
    classDef accent fill:#16A34A,stroke:#16A34A,color:#ffffff
    class D,F accent
```

## Using it

| Need | How |
|---|---|
| Capture while ingesting | `DOCKET_STRUCTURED_EVIDENCE=true` (new or changed files only) |
| Build for one indexed document | `build_for_version(session_factory, store, version_id, settings=...)` |
| Find a clause or section | `StructureReader.sections(allowed_version_ids, number="2.5")` or `title=...` |
| Find table rows | `StructureReader.rows(allowed_version_ids, where={"Part number": "FV-4020"}, sheet=None)` |

Nothing is rebuilt automatically.

## Storage format

One JSON file per evidence version: `evidence_store/structure/v1/<evidence_version_id>.json`. No database table, column or migration. Deleting the folder returns the library to its earlier state. Library backups copy the evidence store, so they include it (read from the backup code, not tested). A source purge removes it.

| Key | Content |
|---|---|
| `schema`, `schema_version`, `builder_version` | `docket.structure`, `1`, `1` |
| `identity` | Source id, evidence version id, content hash of the original, file name, parser and parser version |
| `kind` | `document`, `workbook` or `csv` |
| `blocks` | Paragraphs, list items, headings, tables and page furniture in reading order: original text, page, box, character span, passage ids, coverage |
| `sections` | Number, title, basis (`numbering` or `parser_heading`), parent, children, block range |
| `tables` | Columns with header paths, rows, cells, per-page parts, passage ids, coverage |

## Identity model

| Node | Id prefix | Derived from |
|---|---|---|
| Block | `sn_` | Version id, schema version, position, kind, text |
| Section or clause | `ss_` | Version id, schema version, first block, label |
| Table | `st_` | Version id, schema version, position, sheet, column names |
| Column | `sc_` | Table id, column position, name |
| Row | `sr_` | Table id, row position, values |

- The same bytes read by the same parser give the same ids. A changed file is a new evidence version with new ids.
- Passage references are the existing chunk ids; citations are produced by the existing resolver.
- A record is used only if the version is in the caller's scope, current, from an active source, and its content hash matches.
- If a file is re-chunked, references that no longer exist are linked again to the current passages when read.

## Original and derived values

| Field | Meaning |
|---|---|
| `value` | As the parser returned it. Spreadsheet cells keep their type; CSV fields are verbatim, including empty ones |
| `derived` | Number or ISO date, only when unambiguous (`(300)` gives `-300`; `007`, `1.234,5` and `03/04/2026` give nothing) |
| `formula`, `number_format` | Spreadsheet formula and format, stored separately |
| `parser_cells` | A PDF table's cells before Docket's existing table repairs, when they changed |
| `continuation`, `joined_value` | A row cut by a page break: each extracted part, and the inferred whole |

Section nesting is derived, because PDF headings all arrive at one level.

## Examples (public CUAD contract and a scratch test document)

A clause:

```json
{"id": "ss_6fcbee0cb8f0823799b7de86", "number": "2.5", "title": "Non-Compete Covenant",
 "basis": "numbering", "parent_id": "ss_8ebfbfb9727489aca0aceb1e", "child_ids": [],
 "first_block": 146, "end_block": 147}
```

Its paragraph:

```json
{"id": "sn_f0c2a2e47688c53f545d8762", "kind": "paragraph",
 "text": "2.5 Non-Compete Covenant . During the Term, without the prior written approval of Zogenix,…",
 "locators": [{"page": 15, "charspan": [0, 410],
               "bbox": {"l": 50.05, "t": 563.18, "r": 544.95, "b": 518.43, "origin": "BOTTOMLEFT"}}],
 "passages": ["chk_995bae0f544f58de…"], "coverage": 1.0}
```

Looking it up returns the path `2 GRANT OF RIGHTS > 2.5 Non-Compete Covenant`, page 15, the full 410 characters and one cited passage.

A four-page table (pages 1 to 4, headings printed once and carried to the other three), with one row cut by the first page break:

```json
{"id": "sr_e45dfc4a4d4b57eded2d56c7", "index": 19, "locator": {"page": 1, "part": 0, "parser_row": 20},
 "cells": [
   {"column_id": "sc_e5081500c146f915ef4413d9", "value": "FV-4020"},
   {"column_id": "sc_e23fbe287d0083215e59ab66", "value": "Thermocouple",
    "continuation": [{"value": "type U20", "locator": {"page": 2}}],
    "joined_value": "Thermocouple type U20"}],
 "continued": [{"basis": "inferred from a page break", "page": 2}],
 "passages": ["chk_1654cad654aaa07f…", "chk_628749387c33521e…"], "coverage": 1.0}
```

(Boxes and the other three cells are omitted.)

## Test results

| Check | Result |
|---|---|
| New unit tests (numbering, nesting, values, linking, ingestion) | 52 passed |
| New integration test: real PDF through Docling | 1 passed: 120 table rows over 4 pages match what was written; a clause over a page break is returned whole |
| Focused regression, 74 unit test files including the 52 new | 1,242 passed |
| Lint (ruff, error and pyflakes rules) | Clean on new files; one unused import in the ingestion pipeline predates this work |

| Required verification | Covered by |
|---|---|
| Section and clause relationships survive | Contract fixture: parents of articles, clauses, `(a)`, `(i)` |
| Headers stay with rows | CSV, XLSX and multi-page PDF fixtures |
| Values match the originals | Every CSV field, every XLSX cell and every PDF row compared |
| Locators are correct | CSV record and column, XLSX cell, PDF page (the position box is checked for presence only) |
| A split clause is retrieved whole | No single passage held both its start and continuation; the lookup returned both |
| Existing retrieval and citations unaffected | Chunks identical with capture on and off; database unchanged by a build |

No language model was called.

## Existing citations stay compatible

Structure was built on a **copy** of an earlier scratch library, indexed before this work.

| Measure | All 36 PDF, DOCX, XLSX and CSV files | Re-run on 6 files with the committed code |
|---|---|---|
| Database tables unchanged (34) | Yes | Yes |
| Passages whose resolved citation and text are identical (103,944) | All | All |
| Past answer citations resolving identically (228) | All | All |
| Vector files unchanged (names and sizes) | Yes | Yes |

The first run preceded the final section-nesting fix, which does not touch the database or passage linking.

| Linked to existing passages (first run) | Share |
|---|---|
| Paragraph and heading blocks | 3,351 of 3,352 |
| Sections with every block linked | 1,946 of 1,947 |
| PDF and DOCX table rows | 740 of 740 |
| Spreadsheet rows | 819 of 819 |
| CSV rows | 20,083 of 20,083 |

"Linked" means the text was found in the cited passages. It does not show that the parser read the original correctly; that was checked only on the test fixtures. 557 of 1,591 numbered clauses (including their sub-clauses) span more than one passage.

The real library at `~/.local/share/docket` is unchanged (785 files).

## Changed files

| File | Change |
|---|---|
| `infra/parsing/structure.py` | New: clause numbering, section tree, PDF and DOCX extraction |
| `infra/parsing/structure_tabular.py`, `values.py` | New: XLSX and CSV extraction; derived values |
| `infra/evidence/structure_store.py` | New: storage |
| `services/structure/` (`build`, `passages`, `reader`) | New: identity, passage linking, lookup |
| `infra/parsing/docling_wrapper.py` | Optional capture; never fails a parse |
| `services/ingestion/pipeline.py` | Optional capture after chunking; never fails ingestion |
| `services/sources/purge.py` | Removes records on purge |
| `core/config.py`, `interfaces/cli/context.py` | Setting and wiring |
| `infra/parsing/text_family.py` | CSV reading shared, same behaviour |
| `tests/...` (3 files) | New |

Paths are under `backend/src/docket/`.

## Remaining limitations

| Area | Limitation |
|---|---|
| Use | Not connected to answering. Lookup needs a clause number, title words or exact column values; it does not understand questions |
| Nesting | Depends on the parser's paragraphs. A clause starting inside a paragraph is not split. Unnumbered text without a heading, such as a signature block, stays with the preceding clause. Errors found by spot checks were fixed; more are likely |
| Word numbering | DOCX automatic list numbering is untested (the fixture types its numbers) |
| Page-break rows | Joined by a rule: first column blank, under half the columns filled. A row whose first column also wraps stays split |
| Multi-page tables | Linked only with matching headings and column positions; two different tables identical in both cannot be told apart |
| Spreadsheets | The first non-empty row is taken as headings and each sheet as one table; currency is not derived from number formats |
| Formats | No PPTX, mail, HTML or plain text. Scanned pages and multi-column layouts not specifically checked |
| Coverage | No record from the quick first indexing pass or for a duplicate file that reused another's passages; older documents need an explicit build |
| Cost | A build re-parses the original (up to about 135 seconds per contract here). Each lookup reads whole records; a 20,000-row CSV record is 24 MB. Ingestion overhead and lookup speed on large libraries are not measured |
| Numbers | No units from headings, no calculations (the numerical engine is out of scope) |

## Note on an earlier finding

The E1 report said the missed non-compete clause runs into the next passage. In this library the whole clause sits in one passage, starting two thirds of the way in; the next passage only repeats part of it. A lookup by number now returns exactly the clause, but search ranking is unchanged, so that missed answer is **not** fixed.
