# Intelligence / retrieval / parsing references: source-level study

Date 2026-12-23. Clones (shallow) in `/tmp/claude-1000/s/245365216758/scratchpad/refs/intel/`. No external code was executed or installed. Evidence labels: **SC** = source-confirmed (file read), **RM** = README/doc only, **INF** = inference.
Docket read-only; paths below prefixed `W/` = `/home/pc/Desktop/Rajdeep_Dev/Docket/services/document-worker/src/docket/`.

## 1. Repositories

| Repo | Commit (HEAD) | Last commit | License | Main language | Notes |
|---|---|---|---|---|---|
| OpenSPG/KAG | e162ce1884ae9f5d7357091f18be9d2d722c5834 | 2026-11-19 | Apache-2.0 (LICENSE); LEGAL.md says Chinese comments are the governing text | Python (736 .py) | quiet ~5 weeks; needs OpenSPG server (Java) + MySQL/Neo4j-class stores for the full path |
| VectifyAI/PageIndex | 75804be856f44098d955f677d2b6ac83e8a5a4dd | 2026-12-17 | MIT | Python (118 .py) | active; LLM access through litellm; cloud API + local mode |
| infiniflow/ragflow | e210c94f3e457ae98f1c6ee90e3a9593913244f6 | 2026-12-23 | Apache-2.0 | **Go** (5119 .go in `internal/`) + 168 .py (sdk/tools) + web | very active; the Python `deepdoc/` and `rag/` trees are gone, ported to Go (`internal/deepdoc`, `internal/ingestion`). Older Python-era blog knowledge does not apply to this HEAD |
| Cinnamon/kotaemon | 9ad3e4e49aa35b8acddd235918a5d9753c1cfdf9 | 2026-05-30 | Apache-2.0 (LICENSE.txt) | Python (272 .py) + Gradio | stale ~7 months |
| docling-project/docling | 090c784658c79ca9caaab66fc4abbf55ea21d8c5 | 2026-12-22 | MIT | Python (757 .py) | active. The document model lives in a **separate repo**, docling-core (cloned too: c652f3597282e03a82684064e890e57030d4b36a, v2.110.0, MIT) |

Licence cautions (SC where stated): Docling MIT covers code; model weights (layout, TableFormer) are downloaded separately and carry their own terms (**not checked**; Docket already ships Docling so this is a standing item, not new). RAGFlow's DeepDoc ONNX weights are fetched at runtime (`internal/deepdoc/native/testdata_fetch.go`, `go.mod` onnxruntime_go); weight licence **not checked**. RAGFlow `docker/docker-compose-base.yml` pulls Elasticsearch/OpenSearch/Infinity/OceanBase/MySQL images (several with their own non-Apache licences). Any code lift from Apache-2.0 repos needs NOTICE retention.

## 2. KAG (OpenSPG)

| Mechanism | What the source does | Evidence |
|---|---|---|
| Entry / types | Pipeline registry: builder chain (`kag/builder/main_builder.py`, `default_chain.py`) and solver pipelines (`kag/solver/pipeline/kag_static_pipeline.py`, `kag_iterative_pipeline.py`, `naive_rag_pipeline.py`). Interfaces in `kag/interface/{builder,solver,indexer}`. Core data: `kag/builder/model/chunk.py` `Chunk`, `sub_graph.py` `SubGraph`. | SC |
| Chunk <-> knowledge mutual index | The extractor emits, for every extracted node, an edge `node --"source"--> chunk` and adds the chunk itself as a graph node (`kag/builder/component/extractor/schema_free_extractor.py:365-382`, `assemble_sub_graph_with_chunk`; declared indexes `["spo_graph_index","chunk_index"]` at line 105). Retrieval can therefore go entity -> chunk (cite) or chunk -> entities (expand). Docket's KAG-lite already does the same in miniature: every edge keeps its source chunk id (`W/services/documents/kag.py:1-12`, `_provenance` at :362). | SC |
| Logical-form solver | LLM writes a plan in a small DSL: `Retrieval(s=..,p=..,o=..)`, `Math(content=.., target=..)`, `Deduce(op=judgement\|entailment\|extract\|choice\|multiChoice)`, `Output(alias)` (`kag/solver/prompt/lf_static_planning_prompt.py:40-70`, planner `kag/solver/planner/lf_kag_static_planner.py`). Parsing in `kag/common/parser/logic_node_parser.py` (`GetSPONode`, `MathNode`, `DeduceNode`). The plan is constrained by *prompt text and few-shot examples*, with a schema-standardisation pass (`StdSchema`) that maps names to the KG schema. There is no grammar-constrained decoding. | SC |
| Numeric operators | `Math` is executed by `kag/solver/executor/math/py_based_math_executor.py`: the LLM **writes Python**, `run_py_code` (:29-62) runs it in a plain `subprocess` with 5 s timeout, no sandbox, up to `tries=3` regeneration on error. Non-deterministic and a code-execution risk. | SC |
| Semantic alignment | Build-time entity linking/dedup in `kag/builder/component/postprocessor/kag_postprocessor.py` (`_entity_link`, `similarity_based_link`, `external_graph_based_link`) using `knext.search.client.SearchClient` (OpenSPG server, :20,:73-78). Also `aligner/kag_aligner.py` merges subgraphs. | SC |
| Server dependence | Full path needs OpenSPG server (`kag/bridge/spg_server_bridge.py`, `knext/`) plus Neo4j (`kag/common/graphstore/neo4j_graph_store.py`, requirements). A `MemoryGraph` (`kag/common/graphstore/memory_graph.py:53`) exists for server-less use, but entity linking and schema clients still import `knext`. | SC (partial: did not trace every client call) |
| Table handling | `table_extractor.py` turns a table into a pandas frame, makes row/column LLM summaries and sub-graph triples. LLM-interpreted, not exact. | SC |

Decision matrix (KAG):

| Mechanism | Docket equivalent | Decision | Confidence |
|---|---|---|---|
| Chunk-keeps-provenance entity edges | `kag.py` (flag off, 928 lines) | **REJECT** as dependency; already independently reproduced | high |
| Logical-form DSL planner | `tables/plan.py` + `plan_schema.py` (typed Plan, constrained decoder schema, `oneOf` per operation, table enum, `none` refusal) | **REJECT**; Docket's is stricter (decoder-enforced) than KAG's prompt-only DSL | high |
| LLM-generated Python for Math | `tables/engine.py` deterministic compute | **REJECT** (violates deterministic computation and security) | high |
| Schema-standardisation of planned names to KG schema | `question.py` grounding checks | **DEFER**: idea only (name -> schema id normalisation), no code to take | medium |
| Whole KAG / OpenSPG server | n/a | **REJECT** (Java server + graph DB; breaks local-first footprint) | high |

## 3. PageIndex

| Aspect | Finding | Evidence |
|---|---|---|
| Tree construction (PDF) | `pageindex/page_index_classic.py`: `check_toc` (:857) -> `toc_detector_single_page` (:176) finds ToC pages via LLM; three modes: `process_toc_with_page_numbers` (:783), `process_toc_no_page_numbers` (:728), `process_no_toc` (:680, LLM `generate_toc_init/continue` over 20k-token page groups, :519). Then `verify_toc` (:1071) samples titles and `fix_incorrect_toc_with_retries` (:1049, up to 3 attempts); `process_large_node_recursively` (:1175) splits oversized nodes. Dozens to hundreds of LLM calls per document. | SC |
| Tree construction (Markdown) | `page_index_md.py`: `extract_nodes_from_markdown` (:32) is a header regex (`^#{1,6}`, bold lines); the tree is built **without an LLM**; summaries optional (`if_add_node_summary`, :245). | SC |
| Node output | `{title, node_id, start_index/end_index (pages), summary, nodes[]}` (`types.py`). Page-granular, no bbox. | SC |
| Retrieval | Not an index lookup. An LLM **agent loop** (openai-agents via litellm, `local_chat.py`, `max_turns` at :1045) calls tools: `get_document_structure` (`agent_tools.py:911`), `get_page_content` (:1012), `get_document` (:843). Calls per question = number of agent turns (typically 3-8: read structure, choose pages, read, answer), each carrying the whole tree JSON; unbounded except `max_turns`. | SC |
| Small local model | `config.yaml` defaults are hosted models; litellm can route to Ollama, but the classic indexer needs long-context JSON-reliable output (20k-token groups, repeated verification) and the retrieval loop needs reliable tool calling. With qwen3:14b-class models this is **INF: fragile**, untested. | SC (config) + INF |
| Compare to Docket | Docket already builds a section tree deterministically from Docling items (`W/infra/parsing/structure.py` `build_sections`, numbering-derived nesting) and fuses vector+BM25 retrieval. | SC |

| Mechanism | Decision | Why / confidence |
|---|---|---|
| LLM ToC-detect/tree build | **REJECT** | LLM-heavy, page-granular; Docling gives items + levels + bbox for free. High |
| Markdown header-regex tree | **REJECT** | Docket's `chunker._HEADING_RE` (`W/infra/parsing/chunker.py:39`) already does it |
| Agent-navigates-tree retrieval | **DEFER** | Interesting as an optional fallback for "which section holds X" when hybrid retrieval misses; costs many generations; not now. Medium |
| verify-then-fix loop (`verify_toc` + `fix_incorrect_toc_with_retries`) | **ADAPT (idea)** | A bounded verify/repair loop is relevant to planner failures (see section 8). Medium |

## 4. RAGFlow (current HEAD is a Go rewrite)

| Mechanism | Source finding | Evidence |
|---|---|---|
| Layout/table parsing | `internal/deepdoc/parser/pdf/` (layout `layout/`, table `table/`): ONNX layout detector (`native/dla.go`), OCR (`native/ocr_rec.go`, `det.go`) and table-structure recognition (`native/tsr.go`, `tsr_decode.go`) via `onnxruntime_go`; table build `table/table_construct.go`, `table_spans.go`, `table_html.go`, caption merging `merge_captions.go`, cross-page merge `table_merge.go` (+ header tests `table_merge_header_test.go`), orientation `table_orient.go`. | SC |
| Table type | `internal/entity/table.go:19-70`: `TableData{Grid [][]TableCell, HeaderRows, Caption, Page}`, `TableCell{Text, ColSpan, RowSpan, Covered, OriginRow, OriginCol}`. Docling-equivalent information; no per-cell bbox in this struct. | SC |
| Table-aware chunking | `internal/ingestion/component/chunker/table.go` (rows_per_chunk, include_header) and `table_split.go:57 splitLargeTable` (splits by token budget, **re-clones the header grid into each part** via `cloneHeaderGridForPart` :183, handles header spans). | SC |
| Hierarchy | `chunker/hierarchy.go` `buildTree` (:73), `getPaths` (:101): title-level tree, chunks carry heading path; `ingestion/task/indexdoc/parent_child.go:47 MaterializeParentChunks` for parent/child chunks. | SC |
| Positions / citation grounding | Every chunk carries `position_int` rows of five numbers `[page, x0, x1, top, bottom]` (`ingestion/task/indexdoc/position.go:20-36`, "positionsToIntMatrix"). Answer-side citations are prompt-driven: `internal/rag/prompts/citation_prompt.md` + `generator.go` (`[ID:n]` markers). Not verified entailment. | SC (prompt only; not traced end to end) |
| Context assembly | `chunker/title_media_context.go` attaches nearby text to figures/tables; Docket has analogues (`W/infra/parsing/table_context.py attach_context`). | SC (file exists; body not read) |
| Enterprise infra | Needs MySQL, Redis/Valkey, an index engine (ES/OpenSearch/Infinity/OceanBase/others), object store, NATS (`internal/engine/nats`), Docker stack; there is a `desktop` build tag (`engine/backends_desktop.go`) but it is a product shell, not a library. Python 3.13 for the remaining Python pieces. | SC |

| Mechanism | Docket equivalent | Decision | Confidence |
|---|---|---|---|
| Whole RAGFlow stack | n/a | **REJECT** (service stack, Go) | high |
| DeepDoc ONNX layout/TSR | Docling (layout + TableFormer) already in use | **REJECT** as replacement; **DEFER** as an alternative table backend benchmark (needs Go/ONNX build, weights licence unchecked) | medium |
| Split large tables **repeating the header on every part** | `chunker._table_chunks` (`W/infra/parsing/chunker.py:492`), `_compact_header` (:404) | **ADAPT (verify only)**: Docket already repeats headers (`repeats_header` in `table_context.py:151`). Check that header *spans* survive splitting; cheap, no dependency. Medium |
| Position 5-tuple `[page,x0,x1,top,bottom]` per chunk | Docket stores `locator` with bbox in structure blocks (`structure.py:67-80`) but chunk-level locator is page + text span | **ADAPT** (schema idea): carry bbox union into the chunk/evidence unit so the UI can highlight without text search. Medium-high |
| Parent/child chunks | Docket has section-merged chunk (`_merged_section_chunk` :477) | **DEFER** | low |
| Citation prompt `[ID:n]` | Docket: `W/services/query/citations.py`, `citation_audit.py` (deterministic audit) | **REJECT** (Docket's audit is stronger) | high |

## 5. Kotaemon: PDF citation highlighting (SC)

Mechanism is **page + text-span search, not bounding boxes**:
- Retrieved doc metadata carries only `page_label` (set from `prov[0].page_no` in `libs/kotaemon/kotaemon/loaders/docling_loader.py:137,174,201`).
- `ktem/ktem/reasoning/simple.py:361-372` and `libs/kotaemon/kotaemon/indices/qa/citation_qa.py:331-373` compute the LLM-cited span (`span_start:span_end` inside `cur_doc.text`), build `highlight_text`.
- `ktem/ktem/utils/render.py:78-125` emits an anchor `<a class="pdf-link" data-src=PDF data-page=N data-search=highlight_text data-phrase=...>`; `ktem/ktem/assets/js/pdf_viewer.js:112-138` (pdf.js) opens page N and wraps matching **text-layer spans** in `.highlight` by phrase search.
- Bboxes are used only to **crop figure images** (`docling_loader.py:93-110`, `bbox_to_points` in `loaders/utils/box.py`), including the Docling BOTTOMLEFT->TOPLEFT conversion (`_convert_bbox_bl_tl`, :211).
- Failure modes (INF): scanned PDFs without text layer, repeated phrases, hyphenation break matching.

| Mechanism | Decision |
|---|---|
| pdf.js text-span highlight with `page` + phrase | **ADAPT** as the fallback for Docket's evidence inspector when no bbox exists (spreadsheets/DOCX excluded). High |
| Whole Kotaemon UI/app | **REJECT** (Gradio app; stale) |
| Bbox-based highlight | Better than Kotaemon: Docling already supplies `prov.bbox` + `charspan`; Docket stores them (`structure.py:_locators`). **INTEGRATE** into UI via existing data; no external code needed. High |

## 6. Docling / docling-core: metadata available

Verified in docling-core `docling_core/types/doc/`:

| Field | Location | Use |
|---|---|---|
| Provenance `ProvenanceItem{page_no, bbox, charspan}`, `DocItem.prov: list` (multi-page items) | `common/reference.py:324`, `items/node.py:119-125` | page per item, highlight, cross-page items |
| Heading `SectionHeaderItem.level` | `items/text.py:101-106` | hierarchy (but the PDF pipeline emits level 1 for most headings; Docket's own comment `W/infra/parsing/structure.py:13-15` says so. Docling has `HierarchicalChunker`/`HybridChunker` in `transforms/chunker/` which use the doc tree) |
| `TableData{table_cells, num_rows, num_cols, orientation}` + `grid`, `get_row_bounding_boxes`, `get_column_bounding_boxes` | `items/table/table_data.py:154-212,412,504` | exact grid |
| `TableCell{bbox, row_span, col_span, start/end_row/col_offset_idx, text, column_header, row_header, row_section, fillable}` | `table_data.py:21-45` | span-correct grid, header flags, **row_section** (section rows inside tables) |
| `FloatingItem.captions/references/footnotes: list[RefItem]`, `caption_text(doc)` | `items/node.py:204-216` | caption linkage (ref based, not proximity) |
| `ContentLayer` BODY/FURNITURE/BACKGROUND/INVISIBLE/NOTES | `common/content_layer.py` | header/footer exclusion |
| Page sizes, page images (`doc.pages[n].size`, `ImageRef`) | `document.py` | bbox normalisation, crops |

### Where Docket already uses them, and where it still guesses

Docket already captures much of this: `W/infra/parsing/structure.py` `extract_docling` (:347) reads `iterate_items` over BODY+FURNITURE, bbox/charspan (`_locators` :67), per-cell spans and `column_header`/`row_header` (`_cell_record` :235, `_header_rows` :263, `_header_paths` :274), captions via refs (`resolve_refs`, `table_context.py:330`), parser heading level (`parser_level` :469). Flag `structured_evidence: bool = True` (`W/core/config.py:132`). Docket dependency is unpinned: `docling` in `services/document-worker/pyproject.toml:11`.

Remaining heuristic reconstruction that Docling fields could replace or reduce (candidate list, **not** all safe):

| Docket heuristic | File | Docling field that could replace it | Judgement |
|---|---|---|---|
| Chunking re-parses the *markdown export*: `_HEADING_RE` `#{1,3}` (`chunker.py:39,142`), `_iter_sections`, `_segment_section`, `_cells(row)` splitting on `|` (:362) | `W/infra/parsing/chunker.py` | chunk straight from `DoclingDocument` items: `SectionHeaderItem.level`, `TableData.grid`, `prov` (as Docling `HierarchicalChunker` does) | **largest single simplification**; markdown pipes inside cells already need `_UNESCAPED_PIPE_RE` workaround (:364-365). Risk: heading levels are mostly 1 for PDFs, so nesting still needs `read_numbering` (structure.py:100). Medium-high |
| Page markers inserted by forward text search in the markdown (`_insert_page_markers`, `_anchor_pattern`, `_mark_continuations`) | `W/infra/parsing/docling_wrapper.py:173-300` | `item.prov[0].page_no` per item (already the source of the anchors); skip the markdown round trip if chunker consumes items. Tables/formulas "won't be found verbatim" (their own docstring) so pages for table chunks are weaker than they need to be | **replace** with item-driven paging. High |
| Header-row inference when parser flags none (`infer_header_row`, `promote_header`, `_credible_year_header`) | `W/infra/parsing/table_context.py:76-150` | `TableCell.column_header` / `row_header`, `row_section` (Docket reads column_header only, `structure.py:268`) | **keep** (needed where TableFormer misses headers) but gate on `header_basis == "none"`; use `row_header` and `row_section` which are unused today |
| Row/column geometry repair (column order, continuation headings, regrid) | `W/infra/parsing/table_repair.py`, `table_regrid.py` | `get_row_bounding_boxes`/`get_column_bounding_boxes` in `table_data.py:412,504` | partial: these helpers can replace hand-rolled median/bucketing; the *repairs themselves* (cross-page continuation, reordered cells) are not in Docling. **Keep** |
| Caption detection by text pattern "Table <id>" on the preceding line | `W/infra/parsing/chunker.py:187 _table_caption`, `_CAPTION_RE` | `TableItem.captions` refs + `caption_text` | **replace** where chunker consumes items; fall back to regex for non-Docling sources (xlsx/pptx) |
| Furniture detection (headers/footers) | `structure.py:356-360` | `ContentLayer.FURNITURE` | already used |
| Section nesting from clause numbering | `structure.py:94-141 read_numbering/build_sections` | `SectionHeaderItem.level` | **keep**: parser level is flat for these PDFs (own comment); Docling levels would only help DOCX/HTML/Markdown where styles give real levels. Add: prefer `level` when it varies within a document. |
| Text-layer vs parser words equality checks | `table_regrid.py` | `charspan`, `TextCell` bboxes | keep |

Decision: **INTEGRATE deeper (ADAPT in place)**. This is already the in-tree dependency, no new code or licence. Highest-value change, in order: (1) chunk from items instead of markdown (removes the pipe/heading/page-marker round trips); (2) use `row_header`/`row_section` and caption refs; (3) pin `docling`/`docling-core` versions (currently unpinned) and add a golden-structure regression test. Evidence: SC for fields and for Docket call sites; **effect on accuracy unmeasured**.

## 7. Master decision table

| # | Mechanism | Source | Decision | Conf. | Evidence |
|---|---|---|---|---|---|
| 1 | Docling items as the chunking source (drop markdown re-parse) | Docling | **ADAPT / INTEGRATE** | med-high | SC |
| 2 | `row_header`, `row_section`, caption refs, per-cell bbox usage | Docling | **INTEGRATE** | high | SC |
| 3 | Chunk-level bbox union for UI highlight | RAGFlow `position_int`, Docling prov | **ADAPT** | med-high | SC |
| 4 | pdf.js phrase highlight fallback | Kotaemon | **ADAPT** (fallback only) | high | SC |
| 5 | Header-grid cloning when splitting tables | RAGFlow `table_split.go:183` | **ADAPT** (verify Docket parity) | med | SC |
| 6 | Bounded verify-and-repair loop | PageIndex `verify_toc` / `fix_incorrect_toc_with_retries` | **ADAPT (idea)** | med | SC |
| 7 | Tree navigation by agent | PageIndex | **DEFER** | med | SC |
| 8 | LLM ToC tree building | PageIndex | **REJECT** | high | SC |
| 9 | Logical-form DSL planner | KAG | **REJECT** (Docket's is decoder-constrained) | high | SC |
| 10 | LLM-written-Python Math | KAG | **REJECT** | high | SC |
| 11 | Entity<->chunk provenance edges | KAG | already in KAG-lite; no reuse | high | SC |
| 12 | OpenSPG server / graph DB | KAG | **REJECT** | high | SC |
| 13 | RAGFlow stack / DeepDoc ONNX | RAGFlow | **REJECT** stack; **DEFER** DeepDoc-vs-TableFormer benchmark | med | SC (parse code) / RM (benchmarks) |
| 14 | Citation prompt/format | RAGFlow, Kotaemon | **REJECT** (Docket audits citations deterministically) | high | SC |
| 15 | Kotaemon app | Kotaemon | **REJECT** | high | SC |

Nothing here justifies adding a new dependency. REUSE (take code as is): none. The valuable output is mostly *ideas* confirming Docket's direction.

## 8. Docket failure a078 (planner invents Category filters on a generic sum)

Facts (SC, from `research/overnight-engineering/2026-12-23-0100/stage4b/REPORT.md:23`): planner emitted `sum` of Year 1 with four invented Category filters; oracle plan is `columns_sum` over Year 1-3; validation caught it; result is a safe false refusal. Overnight report: "dropping invented filters on generic sums (a078) — too risky" was rejected.

What the references offer:
- **KAG schema-constrained logical form: no.** KAG constrains plans by prompt and a schema-name standardiser; Docket already has *stronger* structural constraint (`W/services/tables/plan_schema.py`: `oneOf` per operation, table enum, decoder-enforced). The a078 failure is *semantic* (a structurally valid filter whose value is not in the question), which neither KAG nor structured decoding addresses. KAG also has no ungrounded-filter check. Claim: KAG cannot plausibly fix a078.
- Docket's existing control is `normalize_plan` (`W/services/tables/question.py:400`), which drops ungrounded filters **only** for `lookup` plans on output columns (comment at :410 explains why a many-row filter is not touched). Extending it to `sum` was judged risky; I agree with that call without new evidence.
- **Plausible, unproven:** a PageIndex-style bounded verify-then-repair step: when validation refuses with a *specific, machine-readable reason* ("filter values X not in question or table for column Category"), re-prompt the planner once with that reason (same pattern as `fix_incorrect_toc_with_retries`, `page_index_classic.py:1049`, max 3 attempts there; one would do). Adds at most one generation per refused plan; keeps validation authoritative so a wrong answer cannot be introduced by the repair. Needs a measurement: it can turn a safe refusal into a *confidently wrong* answer only if validation passes a wrong plan, which the grounding check currently prevents. Confidence it fixes a078: low-medium (the model may re-invent filters); confidence it is safe: medium-high.
- Alternative (no model): require explicit measure scope, i.e. when the question names no category value, constrain the schema's `filters` to the empty list for `sum` (decoder-level `maxItems: 0` for ungrounded columns). That is a Docket-internal change, not from any reference; the overnight report's caution applies (a generic sum that really needs a filter would be refused).

Conclusion: no external mechanism fixes a078; best lead is internal (constrained filter vocabulary, or one reason-fed retry). Not a reason to import KAG.

## 9. Limits of this study

- RAGFlow citation end-to-end and `title_media_context.go` bodies not traced; RAGFlow deepdoc model licences, Docling model-weight licences, and runtime benchmarks were **not** checked.
- PageIndex LLM-call counts per question are structural estimates from the loop design, not measured.
- KAG client-level server dependence was traced for postprocessor/aligner/stores, not for every executor.
- No Docket behaviour was run; accuracy effects of Docling-first chunking are unmeasured.
