# Q4 - Performance

Evidence classes: RECORDED TRACES = the 180 per-question traces in `research/intelligence-recovery/2026-12-23-1853/closure/regression43_final2..5/raw` (4 runs, 45 questions, model-run, already paid for). DETERMINISTIC = measurements made now on this CPU-only machine (32 processors, no CUDA, 30 GiB), no model call, no embedding, scratch files only. Scripts: `research/intelligence-engineering/2026-12-24-0030/q4/`. No prompt, option or sampling change was made, so no regression run is required for what was changed.

## Where the time goes (recorded traces)

| Phase | Share of all wall time |
|---|---|
| generation (answer model) | 82.8 % |
| compute (table planner call) | 12.8 % |
| overhead | 3.5 % |
| prompt assembly | 0.6 % |
| search | 0.3 % |
| scope, citation validation, resolve, identity, rewrite | < 0.1 % |

Wall time per question: p50 2.8 s, p90 17.2 s, p99 55.0 s, max 90.2 s, mean 6.9 s. Generations per question: 132 with one, 40 with two, 8 with none.

Tail latency is model decode, not Docket code:
- The slow questions are `multi_document` route answers (PI06 17-55 s across the four runs with answers of 171-749 characters, TV04 18-31 s, MX10 24-25 s, MX02, PT05) and `table` route MP10 (14-16 s, planner plus answer). Same question, same route, 3x spread (PI06): the spread is the length of the thinking block (`answer_think` is on, `num_predict` is 4096).
- A second generation is a retry or a design step: multi-turn questions (28 cases, history rewrite plus answer), MX10/PI06 (citation or completeness repair after `citation_irrelevant`, `figure_off_topic`), MP10 (planner plus answer). These are correctness features and were not touched.
- Retrieval and search: under 0.05 s per question.

Candidate levers that WOULD change outputs and so need a regression run before use (not done, not applied; the 16 remaining generations are reserved):
1. A thinking-length bound for `multi_document` answers (cap `num_predict` for thinking, or `answer_think` off by an eligibility rule like `adaptive.py` has for single-document lookups).
2. Reuse of the first answer's validated citations to avoid the repair generation where the violation is only `citation_irrelevant`.
3. Ollama `keep_alive` (not set anywhere, so the server default of 5 minutes applies and a quiet desktop pays a cold model load on the next question). No output change, but it holds VRAM or RAM and needs a live measurement with the model server, which is a generation workload.

## Planner context (deterministic)

`tables/query.py::describe` bounds what the planner sees (max 12 values per column, 3 sample rows, bounded named columns). Measured prompt text for one table: 200 rows x 8 columns = 416 characters, 2000 x 20 = 1013, 5000 x 40 = 2013, and the construction time 2 ms, 72 ms, 541 ms. The planner context is small and bounded; the "excessive planner context" suspicion is not supported for the table planner. The answer prompt is already fitted to `num_ctx - answer_token_reserve` (8192 - 1024) with protected chunks. No change.

## Ingestion (deterministic)

Per-stage profile of `DoclingParser.parse` (`q4/` and the profiling run): Docling's converter is 99.9 % of parse time. Docket's own repair, regrid, text recovery, paging, capture and export steps sum to under 0.05 s for a 5-page PDF. Chunking the 63 KB design document takes 11 ms (the first call, 2.3 s, loads the tokenizer once). Redundant work inside Docket is therefore not where ingestion time goes, and the double Markdown export (0.009 s) was left alone.

Changes (all in `services/document-worker/src/docket/infra/parsing/docling_wrapper.py` and `.../services/ingestion/parse_pool.py`):

1. Docling model threads. Docling defaults to 4 threads. A 5-page PDF (`grouped_continued.pdf`), CPU only, repeated runs: 4 threads 8.1 / 7.9 s, 8 threads 4.9 / 5.0 s, 16 threads 5.0 / 4.9 s; the exported Markdown was identical for 4, 8 and 16. New `parse_threads()`: each parse worker uses the processors its siblings leave, between 4 and 8 (`DOCKET_PARSE_THREADS` overrides). With the default 4 workers on 16 processors nothing changes (4); a single worker gets 8; this 32-processor box with 4 workers gets 8. Whole 12-file PDF fixture set, flag off: 36.0 s before, 29.3 s and 22.2 s in two runs after (run-to-run noise is large; the single-file measurement above is the clean one).
2. `pdf_skip_ocr_with_text_layer` was a dead setting. `DoclingParser` accepted the argument and never stored it, and `parse` called a `_build_converter` that did not exist, so enabling it would have raised `AttributeError`. It is now implemented (converter with `do_ocr=False`, built once on demand, used only when `pdf_has_text_layer` is true on at least 90 % of pages). Measured on the 12 text-layer PDFs (10 table fixtures, contract, handbook), threads fixed: 22.2 s with OCR, 12.5 s without; the markdown, the page-marked markdown and the full captured structure (cell boxes included) were identical on 12 of 12 files. The default stays OFF: pages that carry text only inside embedded images would lose that text, and the corpus has none to test. Recommendation: enable after a check on a scanned-plus-text mixed set.
3. `DoclingParser.parse` with a plain `str` path crashed after a table repair was logged (`path.name`). It now coerces to `Path`.
4. Worker memory. One worker parsing the same 5-page PDF ten times grew from 1,891 to 2,685 MiB (about 90 MiB per parse, not returned after `gc.collect()`; idle release already existed). `ParsePool` workers are now replaced after `DOCKET_PARSE_RECYCLE_AFTER` parses (default 50, 0 = never), between files, so nothing in flight is lost; cost is one model load per 50 parses. An in-process (sequential) parser is not recycled. The cause of the growth inside Docling was not found.

Resource cleanup audit: every `pdfium.PdfDocument`, page and textpage in `docling_wrapper`, `fast_text`, `pdf_marks`, `table_regrid` and `table_text_recovery` is closed in a `finally`; `ParsePool` stops workers on idle, timeout and close and its tests assert no child processes remain; no change needed. `PDF_PAGE_QUEUE = 12` already bounds long-PDF memory.

## Verification

- `tests/unit` full run before the final edits: no failures (135 log lines, no F/E).
- After the edits: `tests/unit/ingestion`, `test_native_chunking_real.py`, `test_parse_performance.py` (new): 1277 passed in 270 s, including real-Docling PDF tests. `test_parse_pool.py` 24 passed (one new recycle test). New tests: thread arithmetic and override, skip-OCR path used and giving identical text for a `str` path.
- Security and correctness: no change to prompts, validators, authorisation, scope, citations or grading; parse output unchanged byte for byte in every comparison above.

## Not done / blockers

- No live latency, VRAM or keep_alive measurement (needs the model server; generation allowance reserved).
- Levers 1-3 above need a model regression run.
- GPU behaviour of the thread change is untested (this machine has no CUDA); with a GPU layout model the gain may be smaller.
- Docling's per-parse memory growth is mitigated by recycling, not fixed.
