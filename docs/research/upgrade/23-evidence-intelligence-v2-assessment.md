# 23. Evidence Intelligence Engine v2: architecture assessment

2026-12-01. Source assessment of `rust-app` at `e2a5583`. Nothing was implemented or benchmarked. Paths are under `backend/src/docket/` unless stated.

## Bottom line

Docket's evidence identity, authorization and citation plumbing are sound and should be kept. The accuracy gaps are in finding the right passage, keeping document structure, and checking what the answer claims.

| Priority | Change | Main errors addressed |
|---|---|---|
| 1 | Identity-first retrieval | Named contract found, clause not sent; party names missing; answers about absent documents |
| 2 | Structured table evidence with deterministic operations | CSV failures, wrong table rows, wrong sums and counts |
| 3 | Claim-level grounding gate | Confident answers the cited text does not support |

None of this shows a path to 95% yet. No independently human-graded, real-document result was found.

## Observed errors this is based on

| Evidence (earlier rounds; grading was by an AI assistant) | Finding |
|---|---|
| Phase 1 baseline, public contracts | 16/28 fully correct; 9 of the 12 others were retrieval misses; 3 confident errors |
| Preview 3 root causes | Title and party words dominate both searches. With names removed and search limited to the contract, 5 of 6 missed clauses ranked first |
| Preview 4 named-document experiment (84 runs) | Correct 60 to 71, false statements 6 to 3; false answers on absent contracts 3 of 60 to 0. Gain not statistically established |
| Beta round, synthetic files | 21 of 29 failing runs were CSV: value and row never retrieved together |
| CSV row-evidence experiment (90 runs) | Correct 18 to 64, wrong 9 to 0; no aggregate answered; long rows worse |
| Wrong-row round, PDF tables | Row grounding and table repair: wrong-row answers 10 to 0 (already merged) |

## Capability assessment

**Full** = on by default and used. **Partial** = used, with the stated gap. **Experimental** = flagged off, unused, or on a branch or script only. **Missing** = not found.

| # | Capability | Status | Source and gap |
|---|---|---|---|
| 1 | Document parsing | Full | `infra/parsing/docling_wrapper.DoclingParser.parse`; native XLSX, PPTX, text and mail readers |
| 1 | Structured document representation | **Missing** | `parse` returns markdown and page markers; the Docling document object is discarded |
| 2 | Evidence provenance | Full | `core/db/models` (`EvidenceVersion`, `EvidenceUnit.locator_json`, `Chunk` pages); `infra/retrieval/resolver.format_location` |
| 2 | Section hierarchy | Partial | `chunker._iter_sections` reads heading levels, but PDFs come out flat: 543 of 551 units in the 12 test contracts have depth 1. Missed headings leave a wrong section label |
| 2 | Tables, rows, columns | Partial | XLSX keeps rows and ranges. PDF tables are pipe text, re-parsed at query time (`services/query/table_rows.tables`). CSV is one passage per cell (`text_family._csv_blocks`) |
| 2 | PDF table repair | Full (digital PDFs) | `table_regrid.regrid_tables`, `table_repair.repair_tables`; scanned and some merged layouts remain |
| 3 | Chunking | Full | `chunker.chunk_document`: 200 words, 40 overlap, 512-token cap, table cuts on row boundaries |
| 3 | Contextual metadata | Partial | `infra/index/context.index_text_for_chunk` adds file name and headings. No title, parties or document type |
| 3 | Hierarchical (parent/child) chunking | Missing | Docling's `HybridChunker` is installed and unused |
| 4 | BM25 and vector retrieval | Full | `retrieval/hybrid.fts_search`, `vector_search`, `hybrid_search`: 30 per leg, 12 sent; `id_followup` adds exact identifier matches |
| 4 | Query instruction, reserved vector slots | Experimental | Off; the instruction lowered recall; slots are on `exp/retrieval-vector-slots` |
| 5 | Explicit file-name scoping | Full | `services/query/signals.extract_signals`, `QueryService._classify_named_sources` |
| 5 | Title and party identity | **Experimental** | Off: `documents/identity.IdentityIndex`, `documents/kag.py`, `documents/routing.py`, `documents/layer.lookup_answer`. Unmerged: `named_document.py` on `exp/named-document-first`. `documents` tables are empty under default settings |
| 6 | Candidate fusion | Full | `hybrid.reciprocal_rank_fusion`: unweighted, k = 60 |
| 6 | Reranking | Experimental (script only) | `evals/suites/experiments/e4_pool_rerank.py`. Part 05 section 7 decided to add one; no product code |
| 7 | Query classification | Partial | `classifier.HeuristicQueryClassifier` chooses fast or agent by phrase. `query/routing.classify_route` is unused. Follow-up rewrite is live |
| 7 | Question decomposition | Missing | The agent (`services/agent/graph.py`) can search again but nothing plans sub-questions |
| 8 | Deterministic numeric answering | Partial | `agent/calculator.calculate` (XLSX only, agent path); `query/compute.py` off; no CSV or PDF table aggregation |
| 8 | Deterministic factual answering | Partial | Named PDF row check is on (`QueryService._row_check`); contract field lookup is off |
| 9 | Citation tag validation | Full | `query/citations.validate_citations`, `QueryService._finalize_answer`: one repair, then abstain |
| 9 | Claim-level verification | **Missing** in production | `query/trust.py` defines claim types that nothing else uses; `eval/judge.py` runs offline only |
| 10 | Citation authorization | Full | Eligibility filtered in every search leg; `QueryService._citation_grants`; `retrieval/evidence_read` limits reads to allowed versions |
| 10 | Completeness | Partial | `query/completeness.check_completeness` runs only when two or more files are named |
| 10 | Abstention | Partial | Model's fixed sentence plus reason codes; no check that evidence is sufficient before answering |
| 11 | Scoring, judge, failure attribution, statistics | Full | `eval/scoring.score_run`, `judge.judge_runs`, `report.classify_failure`, `stats.py`, `manifest.py`; gold sets in `evals/suites/` |
| 11 | Real-document, human-labelled evaluation | Missing | Tooling exists (`evals/private-kit`, `eval/calibration_sheet.py`); no results found. Public gold has known defects (Phase 1 report) |

## Against the target engine

| Target component | Today | Verdict |
|---|---|---|
| Docling structured representation | Used only to export markdown | Adopt (change 2) |
| Hierarchical and contextual chunking | File and heading prefix only | Add document identity (change 1) and table rows (change 2). Do not re-chunk everything |
| BM25 and vector retrieval | In place | Keep |
| Local cross-encoder reranking | Not in product | Defer, see below |
| Adaptive routing | Regex fast/agent | Extend only as far as changes 1 and 2 need |
| Deterministic table and numeric operations | Spreadsheets only, mostly off | Adopt (change 2) |
| Claim-level grounding | Tag check only | Adopt in stages (change 3) |

**Why reranking is not in the top three.** It cannot recover a passage outside the candidate pool: in Phase 1, two of six named-contract misses were outside 30 per leg, while four were inside the fused list. In the earlier test, compared with today's default (30 per leg, 12 sent), the better reranker gained 4 of 46 on a hard numeric set and none on the main set of 38 (the 14B model tied; the 8B model lost one). Ollama had no rerank endpoint when tested, and the installed `torch` is a CUDA build, so a cross-encoder runs on CPU here (about 16 s per 30 passages) or needs a new runtime. Include it as one extra arm in experiment 1.

```mermaid
%%{init: {"theme":"base","themeVariables":{"lineColor":"#9CA3AF","fontFamily":"sans-serif"}}}%%
flowchart TD
    Q["<b>Question</b><br/>within the user's selected scope"] --> I["<b>1. Resolve documents</b><br/>title, parties, file name"]
    I --> S["<b>Search</b><br/>existing BM25 and vector, inside those documents"]
    S --> T["<b>2. Structured evidence</b><br/>rows, columns, deterministic operations"]
    T --> A["<b>Answer</b><br/>local model, existing citation tags"]
    A --> V["<b>3. Grounding gate</b><br/>claims checked against cited text"]
    V --> R["<b>Result</b><br/>answer, partial answer or stated limitation"]
    classDef card fill:#F9FAFB,stroke:#E5E7EB,color:#111827
    classDef new fill:#F0FDF4,stroke:#16A34A,color:#111827
    class Q,S,A,R card
    class I,T,V new
```

## Change 1: identity-first retrieval

Decide which documents the question is about, search inside them for the rest of the question, and send each result's identifying passage with it.

| Item | Detail |
|---|---|
| Reuse | Resolver on `exp/named-document-first` (`resolve`, `_without_names`); `identity.IdentityIndex`; `documents/builder` and `docket documents build` (works from stored chunks); `hybrid_search(scope_version_ids=...)`; `_ensure_named_coverage` |
| Modify | `QueryService._ask_fast` and `_identity_leg`: today the identity leg searches with the **full question** and adds at most 6 passages, so name words still shape the ranking. Merge the two resolvers into one. Add opening or party passages for library-wide questions. Give the agent path the same scope |
| Hypothesis | Fewer clause misses and fewer borrowed or invented party names. Existing measurements: required evidence in the top 12 rose from 106 to 133 of 188 with identity routing (development data only); the graph variant rose 103 to 119 of 188 in a pre-registered test but gained nothing on PDFs |
| Compatibility and migration | No re-chunking, no chunk ID change, no UI change. Needs `documents` rows backfilled for existing libraries. Risks: wrong document chosen (the main failure mode: refuse or search globally when unsure), duplicate or sibling contracts, unmeasured cost above 20,000 documents. The resolvers were partly tuned on existing questions |
| Smallest experiment | Retrieval only, no answer generation, about 150 questions on contracts never used so far, including absent-document and library-wide ones. Arms: current default; existing identity flag; resolve, strip names and search inside; the same plus party passages; optionally rerank the pool. **Pass:** significant paired gain in required passages sent (McNemar p < 0.05), losses at most a third of gains, no wrong-document narrowing, no scope violation. Only then measure answers |

## Change 2: structured table evidence with deterministic operations

Keep tables as typed rows with column names and provenance, send whole rows, and let code do lookups, counts and sums, with the model choosing only what to select.

| Item | Detail |
|---|---|
| Reuse | Table repair; `table_rows`; `calculator` and its refusal rules (blank cells, mixed units); `compute.parse_plan` (model never supplies a number); `WorkbookReader`; CSV row evidence and its Inspector changes on `exp/csv-row-evidence-v2`; stored originals in the content-addressed evidence store |
| Modify | `docling_wrapper.parse` to keep table cells, headers and section structure; `text_family` and `xlsx_chunker` to emit a common row record; new tables beside `EvidenceUnit`; calculator inputs from CSV and PDF tables; `compute` to refuse when only part of the table is covered |
| Hypothesis | CSV and table lookups improve and aggregates become answerable or are explicitly refused, with no wrong computed values |
| Compatibility and migration | **Highest migration risk.** Chunk IDs derive from version, recipe, order and content; `replace_version_content` deletes old chunks and records aliases only for provisional ones, so re-chunking breaks historical citations. Therefore add the structure alongside existing chunks, keyed to the same evidence version; never rewrite them automatically. A schema migration runs at startup, so require a backup and a tested rollback. PDF cell structure is only as good as extraction; scanned tables stay unsupported. Larger database and import memory |
| Smallest experiment | Scratch only, no schema change: derive row records from the stored CSV and a few digital PDF tables; check cells against known truth; run a code executor with **hand-written** plans on the existing 30 CSV questions plus aggregates, then with model-written plans. **Pass:** hand-written plans all correct (proves the representation); model plans beat 64 of 90, zero wrong values, partial data always refused |

## Change 3: claim-level grounding gate

Before an answer is released, check each factual claim against the passage it cites; remove, repair or declare what fails.

| Item | Detail |
|---|---|
| Reuse | `trust.py` types and abstention codes; number normalisation in `completeness`; the stray-value check in `table_rows`; `eval/judge` prompts and `ClaimJudge`; calculator derivation records; `completeness` and `abstention_reason` fields already in the wire protocol |
| Modify | `QueryService._finalize_answer` (single exit for both paths); hold streaming until checks pass; split answers into cited claims; apply completeness to single-document questions |
| Stages | (a) deterministic: asserted names, dates and literal numbers must appear in the cited passage text, not the file name or location line; derived numbers need a calculation record. (b) a local verifier for relationships, only if measured useful |
| Hypothesis | Confident errors become partial answers or stated limitations. It raises trust more than the correct count. In Phase 1, stage (a) would have a basis to catch 2 of 3 (company names absent from the cited text) but **not** the third: "Delaware" is in the cited passage, about incorporation, so it needs stage (b) |
| Compatibility and migration | No data migration; old answers unchanged. Risks: correct answers rejected; added latency; a second large model does not fit the 16 GB GPU beside the answer model. An earlier literal number check **failed** on derived values: the strict form flagged 26% of correct answers; the tolerant form caught 0 of 5 wrong answers on one set, and 5 of 7 on another while flagging 28% of correct ones. Do not rely on string matching for calculations. Offline judges also passed incomplete answers |
| Smallest experiment | No new answers: replay checks over recorded runs that keep answers and cited text (Phase 1 and the 900 Preview 4 responses). Measure caught wrong answers and flagged correct ones for stage (a), then for one local verifier with latency. **Pass:** catches at least half of reviewed wrong answers and flags at most 2% of correct ones. Have a person confirm the disputed verdicts |

**Order.** Change 1 addresses the largest observed group with the least migration risk. Change 2 precedes change 3 for numbers, because computed values can only be verified from a recorded calculation. Change 3 stage (a) for names can run in parallel if stopping confident errors matters more than raising the correct count. Every acceptance claim needs human-graded questions on representative real documents, which should be prepared alongside experiment 1.
