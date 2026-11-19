# E-A3 pre-registration: independent confirmation of KAG-lite (written before any retrieval query)

Date: 2026-11-19. Branch `e-a1-retrieval-ladder`. Retrieval only. No production change. KAG-lite stays disabled by default whatever the outcome; this experiment can only produce a recommendation.

## Hypothesis
With KAG-lite enabled, all-required-spans Recall@12 on contract clause questions over a 200-document library is higher than with the existing hybrid retriever, on contracts and questions that were not used in E-A1 or E-A2.

## Independent benchmark
- **Corpus:** 200 CUAD v1 contracts as `.txt`, scratch copy `~/docket-ea3/corpus/lib200b`, selected with seed 20261120 from the 271 of 510 CUAD annotated contracts whose file AND company prefix appear in neither the E-A1 CUAD corpus nor the E-A2 library (the remaining contracts were excluded, with every company in them). 70 target contracts (one per company) plus 130 distractors, drawn by the same seeded shuffle. Library tree sha256 `ae142af51b84bc51d1eba72a7fb41ab5c9818961597af4245a7c782445f892c4`; per-file hashes and the source CUAD zip hash are in `ea3_manifest.json` (file sha256 `f4fb279f34bc741802e01332fbf93e342737a07dca668bd1970310fba54eb1f3` at registration).
- **Why `.txt`, not PDF:** removes the E-A2 PDF-versus-text format confound (gold contracts were PDFs, distractors text). It does not exercise the Docling PDF path; PDF behaviour was covered in E-A2 only and remains unconfirmed here.
- **Labels:** CUAD's expert annotations (The Atticus Project, CC BY 4.0) mechanically converted by the existing slice-builder helpers into questions and short verbatim gold spans. **No Docket human reviewed these labels and none is claimed.** This is independent of the E-A1/E-A2 development data (different contracts, companies, questions), not human-validated by this project.
- **Questions:** 72 answerable questions over 39 contracts, 12 clause categories (at most 8 per category except categories with fewer valid candidates, at most 2 per contract), built after indexing the baseline index and seeing chunk text only (never retrieval output). Three document-handle styles, balanced by construction: `named` (title with company, 25), `title` (a title that is unique in the library and names no party; no company, 22), `file` (exact file name reference, 25). Two phrasings: `formal` (CUAD category wording, 37) and `colloquial` (ambiguous clause terminology such as "sole-supplier or lock-in style restriction", 35).
- **Validity checks (done at build time, all passed):** every gold span is verbatim inside one indexed chunk of its gold document; the span is also in no chunk of any other library document (so 0 duplicated-text spans; this excludes boilerplate-heavy candidates, mainly agreement/effective-date clauses (49 candidates dropped), which biases toward distinctive clauses; stated limitation); the handle of every question identifies exactly one library document. Unanswerable questions are not used (retrieval-only).
- **Not independent of one thing:** the question templates and helper code come from the E-A1/E-A2 slice builder, and KAG-lite was developed mainly on CUAD, so this is a different-documents confirmation, not a different-domain one.

## Arms (frozen)
- **A30** existing hybrid: `hybrid_search(top_k=12, pool_k=30)`; embedding `qwen3-embedding:0.6b`; RRF; `retrieval_pool_k=30`, final 12.
- **K30** A30 + production KAG-lite scoping, `QueryService._kag_scope` unmodified, `DOCKET_KAG_SCOPING=on` at ingest of the KAG index, same pool/final/embedding/parsing/chunking, no planner or graph change.
- Indexes: `base` and `kag` (first ingests, primary), `base2` and `kag2` (independent second ingests, replicate). Same files, same settings. Queries are issued against all four. Pool-depth 60 and rerankers are not part of E-A3.
- Code frozen at this commit: `ea3_build.py`, `ea3_collect.py`, `ea3_report.py`, `ea3_common.py` plus the E-A1/E-A2 helpers they import. Any later change to analysis code is a bug fix only and will be listed as an amendment with its reason in the results; no criterion below may change.

## Primary and secondary metrics
Primary: all-required-spans Recall@12 (document-aware: a chunk is evidence only if it contains the span and comes from the gold document), per question binary, K30 vs A30 on index pair 1. Secondary: Recall@5/@10/@12 (span level), MRR, nDCG@10, source precision@12, top-1 correct document, candidate-pool recall (fused top-30 of the baseline), document-level vs chunk-level vs ranking misses. Version correctness: not applicable (one version per document); reported as such.

## Statistics
Exact two-sided McNemar on discordant pairs (gained/lost); paired bootstrap 95% interval on the pass-rate difference; Clopper-Pearson 95% interval on gained/(gained+lost); Wilson 95% intervals per arm. With 72 questions p < 0.05 needs at least 6 gained with 0 lost, 8:1 or 10:2. Subgroups (style, phrasing, category, same-company, activation) are descriptive, not decision criteria. Cross and control pairs (baseline ingest 2 vs 1, baseline on the KAG index vs baseline index) quantify variability.

## Decision rules (all fixed now)
**CONFIRMED** only if every one holds: (1) net gain >= +5 and gains > losses; (2) exact p < 0.05; (3) regression tolerance: losses <= 3 and <= one third of gains; (4) the replicate ingest pair (K30 on `kag2` vs A30 on `base2`) has net >= +3 in the same direction; (5) zero authorization violations (returned chunks from non-active/non-current versions) in every arm; (6) zero graph-provenance violations in both KAG ingests; (7) KAG extra latency p50 <= 0.10 s and p95 <= 0.25 s; (8) ingest wall-time overhead <= 15% versus the mean of the two baseline ingests; (9) SQLite growth <= 15%; (10) peak RSS (parent + largest child) growth <= 20%.
**INCONCLUSIVE:** net >= +3 but significance or replication not met, with the safety/budget criteria met. **NOT CONFIRMED:** net >= +3 but a regression-tolerance or replication criterion fails with p < 0.05 unmet or tolerance broken. **NOT SUPPORTED:** net < +3, or a safety or budget criterion fails.
A CONFIRMED verdict would only justify further validation (PDF path, other contract domains, human-labelled correctness, rollout design); it would not enable KAG-lite.

## Failure analysis (fixed list)
For every changed outcome in either direction: baseline failure class (success, ranking miss, document-level candidate miss, chunk-level candidate miss), whether the right document was retrieved, whether the gold chunk was in the baseline 30-pool, whether KAG changed discovery or ranking, whether the plan's documents equal the gold document, whether the gold chunk is among the clause-matched chunks, activation by handle style (missing company names), and same-company-document effects. KAG is not modified to accommodate any failure.

## Budget
Additional Ollama (GPU) time <= 60 minutes (ledger `~/docket-ea3/gpu_ledger.json`, hard stop 3300 s); four ingests are embedding-bound (about 150 s each). No downloads, no generation, no reranker, no real personal data, scratch only (`DOCKET_DATA_DIR` guard).
