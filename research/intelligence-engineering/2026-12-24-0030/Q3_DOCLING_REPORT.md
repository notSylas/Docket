# Q3 - Docling native structure: deterministic comparison

Evidence class: DETERMINISTIC ONLY. No model generation, no embedding, no network, scratch directories only. No answer-accuracy claim is made or implied.

Decision: native document chunking (`DOCKET_NATIVE_DOCUMENT_CHUNKING`, `Settings.native_document_chunking`) stays default OFF. The structural evidence below is favourable, but the corpus is small and has almost no hard tables, and no model-run regression has been done with the flag on (the 16 remaining generations are reserved). No default was changed and no production code was changed in Q3.

## What was compared

Docling is already the production parser for PDF and Word. The two candidates read the same single parse of each file:

- existing path: Docling Markdown export, then `chunker._iter_sections` (headings only to `###`, tables as exported Markdown).
- native path: the parser's document tree (`extract_docling(native=True)` then `native_chunker.native_sections`), same token caps, windows, table splitting and header repetition (one `chunk_document`).

Harness: `research/intelligence-engineering/2026-12-24-0030/q3/compare_docling.py` (parses once, chunks both ways, compares). Synthetic fixture generator: `q3/make_merged_fixture.py` (merged and multi-level headers, caption, units; converted to PDF with LibreOffice in scratch). Raw results: `q3/results_corpus_docs.json`, `q3/results_pdf_and_synthetic.json`.

Corpus (14 distinct files): the 6 design docx and memos/policy docx from `evals/suites`, `contract.pdf`, `Staff-Handbook.pdf`, `Supplier-Agreement.docx`, the 10 table PDFs in `services/document-worker/tests/fixtures/pdf_totals`, and the generated merged-header report as docx and as PDF.

## Results

| Property | Existing (Markdown) | Native (tree) | Evidence |
|---|---|---|---|
| Numeric tokens in chunk text | baseline | identical multiset on all 14+ files (no figure lost or added) | `numbers_only_in_markdown` and `numbers_only_in_native` empty everywhere |
| Unit tokens (currency, %, bps, FTE etc.) | baseline | identical except grouped_continued.pdf (16 vs 12), explained below | per-chunk check |
| Heading hierarchy | max depth 1-2; PDF headings flat at one level; the Word report's path stops at 2 levels | full path at any depth; Word 3-level report gives `[Harbor Annual Report, 2. Results, 2.1 Revenue]`; PDF contract depth 2 vs 1; merged PDF depth 3 vs 1 | `max_heading_depth`, `heading_paths` |
| Heading as a section boundary | level-3 headings not boundaries in Word (2 units) | every heading is one (4 units) | merged_report.docx |
| Bounding boxes and page regions | none in chunk locators | page plus union box per unit in `locator_json.regions` (PDFs); table cell boxes (22/22 and 150/150 on PDF tables) are stored in the structure body under both paths | `units_with_regions` |
| Merged cells | header text repeated across spans in a second header row ("Region / H1" duplicated) | spans resolved into one column name per leaf ("FY2025 - H1"); Word merged header produces 5 correct columns | merged_report.docx sample |
| Multi-level headers and units in header | two header rows repeated in each table chunk (unit label present only through repeated rows) | joined into the column name, so every table chunk carries the unit ("Revenue (GBP thousands) - Q1") | grouped_continued.pdf: 4 of 4 header cells carry GBP in all 3 native table chunks |
| Captions | printed caption stays as a text line | printed caption kept; parser caption attached as index context | `context` locator |
| Determinism | same hashes on repeat | same hashes on repeat | `native_deterministic` true on all |
| Row coverage | 50 data rows in grouped_continued | the same 50 rows (17+17+16 vs 17+13+17+3) | per-chunk check |

grouped_continued.pdf unit count 16 vs 12 is chunk-count arithmetic: the Markdown path emits 4 table chunks (plus one heading-only chunk), each repeating 4 GBP header cells, the native path emits 3 table chunks, each with 4. No unit is missing from any chunk.

## Observed limits (not fixed)

1. Merged PDF header, second header row. In both paths the PDF `merged_report.pdf` leaves "Region" (a cell spanning two header rows) in the first header row and a blank first cell in the second row. The native path promotes only the first header row, so `H1/H2` are still ordinary rows: the columns read "FY2025", "FY2025", "FY2026", "FY2026". Native Word handled the same layout correctly (the DOCX grid carries the spans). This is a header-band promotion problem in `table_context.py`, not a Docling extraction problem. No change was made: it needs a table regression run to qualify, and a wrong header edit affects numeric answers.
2. Rendered units tokens are the only unit evidence checked. Footnote units, scale words ("in thousands") in table titles on real filings were not in the corpus.
3. The corpus has no scanned PDFs and no multi-page real filings. The existing test suites `test_native_chunker.py` and `test_native_chunking_real.py` (16 tests, real Docling) pass, including exact-figure agreement of the table engine with the flag off and on.

## Preserved properties checklist

- Heading hierarchy: preserved and deeper under native. Table headers: preserved, merged into leaf names. Merged cells: spans resolved (native) vs repeated (existing). Units: preserved in both. Captions: preserved in both. Bounding boxes: native adds per-unit regions. Provenance (page start/end per chunk, parser name and version, `source_ref` per block): present in both; the page bearing is the parser's own page number in native instead of words matched back to a page.

## Qualification needed before default-on

- A model-run table and multi-section regression with the flag on, using a frozen question set (needs generation allowance, not available now).
- A re-ingestion plan: the recipe id changes with the flag (`recipes.py` adds NATIVE_DOCUMENT), so enabling it re-chunks every library document.
- Header-band fix for the limit above, then re-run this harness.

Recommendation: keep OFF. It is a candidate for the next qualification cycle; this report is the deterministic precondition and shows no regression in figures or units on the available files.
