# Docling native document representation: what Docket loses, what is now consumed, measured

Scope: `services/document-worker`. No model, no Ollama, no download: every number below is deterministic (fake hash embeddings, local Docling cache, `HF_HUB_OFFLINE=1`). The generation ledger `research/ledgers/docket-generations.jsonl` was not touched by this work (it shows other writers' kernel/worker lines from the lead's concurrent runs). Strict end-to-end correctness needs the model and is NOT claimed here; see "Model step" at the end.

## 1. What is lost between `DoclingDocument` and stored knowledge

Real conversions of the authored fixtures (4 look-alike reports, DOCX and the same report as LibreOffice PDF; `fixtures.py`) and of the 120-row, 6-page register used by the existing PDF tests.

Already kept (no change needed): `structured_evidence` (default ON) stores a separate record per version built from the Docling tree (`infra/parsing/structure.py extract_docling`): table cells with row/col spans and column_header/row_header flags, header paths, per-cell bbox, page, charspan, reading order, section tree derived from numbering, caption/footnote refs, stable ids. The table engine and `StructureReader` read that record, so **numerical execution never depended on the Markdown**.

Lost, because chunks (the retrieved and cited text) are cut from `export_to_markdown()` (`chunker.chunk_document`):

| # | Loss | Evidence in the fixtures |
|---|---|---|
| L1 | PDF heading hierarchy: Docling labels every PDF heading level 1, Markdown writes all as `##`, chunk `heading_path` has one element, so the document title and parent clause never reach the indexed text | PDF: correct heading path on 4 of 24 headings |
| L2 | Word heading depth: `_HEADING_RE` is `#{1,3}`; Docling writes level n as n+1 `#`, so level 3+ headings are not section boundaries | DOCX: 12 of 24 headings are not units |
| L3 | Citation geometry: chunk locator is page only; bbox exists in the structure record but not on the passage a citation points at | PDF units with bbox: 0 of 28 |
| L4 | Pages come from words matched back to a page by `_insert_page_markers` (a text-anchoring heuristic), not from `prov.page_no` | equal on the fixtures; real risk on repeated text |
| L5 | Captions: the layout model sometimes labels "Table 2: ..." a section heading (splits the section from its table); Docling lists a table's captions after the table, Markdown prints them before | PDF fixture block 38 |
| L6 | Table cells: merged header text is flattened (`Region  Region`, ` - ` joins); spans repeat | cell grid fidelity already 100% in chunks on these fixtures: **no loss measured** |
| L7 | Table-cell leftovers: Docling DOCX lists text of merged cells as body paragraphs under a group child of the table | present in the DOCX conversion (`Region`, `Region` after the table) |

Not a Markdown loss and not addressed: on the PDF fixtures Docling did not flag Table 1's column headers (`header_basis: none`, columns `Column 1..5`), so the table engine refuses PDF totals (`unverified_data`) on both paths. This is the parser/structure layer, identical old and new.

## 2. What was implemented (default OFF)

Flag `native_document_chunking` (`DOCKET_NATIVE_DOCUMENT_CHUNKING=true`, default false; added to the conftest flag-off list).

* `infra/parsing/native_chunker.py` (new, pure): `native_sections(body)` turns the structure body into the `(heading, text, heading_path)` sections the chunker already consumes. No second ingestion engine: Docling is still the only parser, token caps / windows / table splitting / header repetition are still `chunk_document`.
  * hierarchy: parser tree (`parent_ref`) at any depth; for flat PDFs the numbering-derived section tree, plus "document title" nesting (first heading unnumbered, a later top-level heading numbered).
  * tables written from the cell grid (spans repeat across covered columns, header path joined, no invented `Column n` header when none was read, cut rows keep fragments and the headings are repeated before the fragment so `passages.link_document` coverage stays 1.0).
  * pages from `prov.page_no`; a paragraph crossing a page break is split at the parser's own charspan.
  * captions: the parser's caption items are written above their table; a section heading that reads "Table N: ..." is a caption, not a boundary.
  * `regions` (page + union bbox per page; tables apart) stored in the unit's existing `locator_json`: no schema change.
  * text that is the content of a table cell is not repeated as a paragraph.
* `chunker.chunk_document(..., native=None)`: optional argument; `None` is byte-for-byte the old path.
* `structure.extract_docling(..., native=False)`: with the flag, blocks also keep `parent_ref` / `table_content`. Ids hash `(position, kind, text)` only; with the keys stripped the record equals the flag-off record (unit test), and old vs new stored table rows and section labels are equal on all 8 files.
* `DoclingParser(native_structure=...)`, `pipeline._chunk_document` (falls back to Markdown if the tree is missing or anything raises), `docling_recipe` appends `:native_doc=1` to the splitter, so recipe id differs: files read the two ways are never mixed and enabling the flag marks existing documents stale for re-preparation (expected; chunk ids change because chunk text changes).
* Authorization / evidence scope unchanged: chunking is upstream of persistence; reads still go through `permits` / `restrict_versions`. Verified with a real DOCX ingestion under `evidence_scope`.
* Flag OFF: identical behaviour; recipe id unchanged (test).

## 3. Measurements (identical fixtures, old = Markdown chunking, new = native; raw data in `raw/`)

Fixtures: 4 reports x {DOCX, PDF} = 8 files, 2 tables each (Table 1 has a spanning 2-level header and merged row-header cell), 6 headings in 3 levels, PDF 2 pages. Harness: `harness.py`; 16 questions per format (4 per report); gold = the needle strings must all be in one retrieved chunk of the right report.

| Metric | Old | New |
|---|---|---|
| Heading is a unit boundary, all | 36/48 (75%) | 48/48 (100%) |
| ... DOCX | 12/24 | 24/24 |
| ... PDF | 24/24 | 24/24 |
| Heading path == truth, all | 16/48 (33%) | 48/48 (100%) |
| ... PDF | 4/24 | 24/24 |
| Table body cells at the right column | 232/232 | 232/232 |
| Table header leaf cells | 64/64 | 64/64 |
| Spanning group header present over its 4 columns | 32/32 | 32/32 |
| Tables found / stray rows | 16/16 / 0 | 16/16 / 0 |
| PDF units with bbox region | 0/28 | 24/24 |
| PDF units with a table region | 0 | 8/8 tables |
| PDF chunks with a page | 36/36 | 32/32 |
| Recall PDF, FTS top1 / top3 / top5 | 1 / 9 / 16 of 16 | 16 / 16 / 16 |
| Recall PDF, fused (fake vectors) top1 / top3 / top5 | 1 / 6 / 11 | 16 / 16 / 16 |
| Recall DOCX, FTS and fused, top1/3/5 | 16 / 16 / 16 | 16 / 16 / 16 |
| Table engine, 8 files (Q3 sum, terms sum) | DOCX exact+verified; PDF refused | identical |
| Stored structure rows/sections | | equal to old on all 8 files |
| Determinism (2 ingests, same bytes) | chunk text and pages equal | equal |
| 120-row, 6-page register, row->passage coverage | min 1.0, 18 chunks, pages 1-6 | min 1.0, 16 chunks, pages 1-6 |

Latency and memory (8 files, whole `run_ingestion_for_source`, warm converter, median of 5, two repeated measurements per path, 32-core shared box with other agents running):

| | Old | New |
|---|---|---|
| Total ingestion median (s) | 13.17, 13.57 | 13.23, 13.04 |
| Docling parse share (s) | 13.03, 13.42 | 13.09, 12.91 |
| Chunk stage (ms) | 2.2 | 2.6 |
| Peak RSS, process (MB) | 3990, 3892 | 3774, 4025 |

Reading: ingestion time and RSS are dominated by Docling model inference and are indistinguishable between the paths (spread between the two repeats of one path is larger than the old/new difference). The chunk stage costs about 0.4 ms more over 8 files. No memory or latency claim beyond "no measurable change".

### How to read the recall gain (do not oversell)

The fixtures are deliberately look-alike: four reports with identical headings and table shapes where the company name sits only in the title. On the old PDF path a table or paragraph chunk carries only its own flat heading, so the index text for "Revenue by Region" under four different companies is nearly the same and ranking is by luck at top-1. The new path puts the title and parent headings into `heading_path`, which `infra/index/context.py` prefixes to the indexed text. The gain is therefore **"entity identity that lives only in a parent heading becomes searchable"**, not general retrieval accuracy; DOCX showed no gain because Docling's DOCX tree and the old path already kept the title on the path. With distinct documents the old path would also score high. The cell-grid, header and number fidelity did not change at all, and the table engine is untouched.

## 4. Conclusion on the flag

Measured structural and locator gains are real and have no measured cost, and the new path matched the old on table fidelity, structure record, determinism, and the 120-row multi-page register. Evidence of better *answers* is absent until the model step. Recommendation: **leave the flag OFF** by default; enable it in the model step below. Turning it on re-prepares existing libraries (new recipe id).

Open risks (unverified): scanned/OCR PDFs, PPTX and spreadsheets are not routed through this path; no DOCX with a real multi-page table; the "document title" rule is a heuristic (first heading unnumbered, another top-level heading numbered) that could nest a heading under a title that is really a chapter; `--rechunk` re-parses the stored original with the configured parser, so it follows the flag (not exercised here); unit `locator_json["regions"]` is per section, not per chunk (no `Chunk` schema change was made); the PDF header-not-detected problem for Table 1 (section 1) is untouched.

## 5. Model step (to be run by the lead; not run here)

Pairs and fixtures: `model_step_pairs.json` (6 questions, answers computed from `fixtures.py`), fixtures built by `python fixtures.py <dir>` (PDF + DOCX for 4 companies). 6 questions x 2 paths = 12 generations. Use the PDFs (the DOCX path already scored 16/16 retrieval).

```
cd services/document-worker
export PYTHONPATH=$PWD/src:$PWD/../../tooling/alpha HF_HUB_OFFLINE=1
python ../../research/opensource-engineering/2026-12-23-1547/docling/fixtures.py $SCRATCH/fx
for FLAG in false true; do
  export DOCKET_DATA_DIR=$SCRATCH/lib-$FLAG DOCKET_NATIVE_DOCUMENT_CHUNKING=$FLAG   # scratch library, never the real one
  .venv/bin/docket sources add $SCRATCH/fx/pdf && .venv/bin/docket ingest --all
  # then, with the lead's generation ledger env (ALPHA_GEN_LOG / ALPHA_GEN_CAP) set, one `docket query "<question>"`
  # per entry in model_step_pairs.json  (6 per library)
done
```
Strict scoring: the figure in `gold_answer` is the answer, a citation points to the named report, no other report's figure appears. Expect PDF totals ("total Q3") to depend on the model summing from chunk text because the table engine refuses that PDF table (section 1).

## 6. Reproduce

```
cd services/document-worker; export PYTHONPATH=$PWD/src:$PWD/../../tooling/alpha HF_HUB_OFFLINE=1
R=../../research/opensource-engineering/2026-12-23-1547/docling
.venv/bin/python $R/fixtures.py $SCRATCH/fx
.venv/bin/python $R/harness.py --fixtures $SCRATCH/fx --path old --mode quality --out old.json   # also: --path new, --mode perf
.venv/bin/python $R/multipage_check.py        # 120-row register, old vs new
.venv/bin/python -m pytest tests/unit/test_native_chunker.py tests/unit/test_native_chunking_real.py -q
```
Files: `fixtures.py`, `harness.py`, `multipage_check.py`, `model_step_pairs.json`, `raw/*.json`.
