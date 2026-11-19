# E-A2 pre-registration (written before any run)

Date: 2026-11-19. Branch `e-a1-retrieval-ladder` (continuing; E-A1 commits preserved). Retrieval only. No production change. Nothing here approves any candidate for the default path.

## Questions
1. Does KAG-lite improve retrieval on a 200-document public contract library?
2. Where is gold evidence lost: candidate generation (not in the fused pool) or final ranking (in the pool, not in the final 12)?
3. Exploratory: does a per-leg candidate depth of 60 instead of 30 change either, with the final context fixed at 12?

## Corpus (verified before this file was written)
`~/docket-scale/libs/lib200`: 200 files = 12 CUAD contract PDFs (`contracts/`) + 188 `.txt` contracts (`distractors/`). No duplicate SHA-256. The 12 PDFs are byte-identical to `evals/suites/external/cuad/corpus/contracts`. All 188 distractors are byte-identical to `~/docket-scale/cuad_v1/full_contract_txt`. The library is **copied** to `~/docket-ea2/corpus/lib200` (hash-verified) and every index is built from the copy; the original is never opened for writing. Source: CUAD v1 (public, CC BY 4.0).

Known property that changes the metric: 6 of 51 gold spans (govlaw boilerplate) also occur verbatim in distractor files. A span-in-chunk test would credit chunks from the wrong contract. **Relevance is therefore document-aware**: a chunk counts as evidence for a span only if it contains the span AND comes from a gold document of that question. (E-A1 used the span-only rule on a 12-document library where this ambiguity was absent.)

Versions: each document has one version; "correct-version precision" is not measurable here and is reported as not applicable. Correct-source precision is measured.

## Query sets (fixed now)
- **Primary (n = 23):** answerable questions of `gold-cuad-scale.yaml` (single named contract, 12 clause categories). Not retrieved or viewed in E-A1 (it was the held-out role). Caveat: same 12 gold contracts and same clause topics as the E-A1 dev CUAD set, where KAG showed 4 gained / 0 lost at 12 contracts, so this is a scale replication with new questions, not an independent corpus.
- **Exploratory cross-document (composed, mechanical):** pairs of the primary/gold-cuad single-document questions of the same clause category over two different contracts, joined as one question naming both contracts; gold = both spans, each in its own contract; all-spans needs both. Built by a script, not model-written; labelled `composed`, not human-reviewed.
- **Excluded:** the 5 library-wide `cuad-x-govlaw-*` questions of `gold-cuad.yaml` (they ask which contracts in the library are governed by a state's law; at 200 documents distractors also qualify, so their gold is invalid), the 6 unanswerable questions (no evidence to retrieve), and `gold-cuad.yaml`'s dev questions (already seen in E-A1).
- Questions whose gold span cannot be found in a chunk of its gold document after ingestion are listed and excluded from all arms identically.

## Arms (same documents, queries, embedding model, RRF, ranking budget: final 12)
- **A30** production hybrid: `pool_k=30` per leg, fused, final 12.
- **K30** A30 + production KAG-lite scoping (`QueryService._kag_scope` executed unchanged), graph built at ingest, same `pool_k`.
- **A60 / K60** exploratory depth 60 per leg, final still 12.
Baseline index (no graph) and KAG index (graph built) are separate scratch ingests so indexing overhead is measured; A30 is also run on the KAG index as an additivity control (graph build must not change baseline retrieval).

## Metrics
Candidate-pool evidence recall (gold present in the fused top-N list, N = pool depth), all-required-spans recall@12 (**primary endpoint**), recall@5/@10/@12, MRR, nDCG@10 (graded, ideal within the list), source precision@12 and top-1 correct-source, p50/p95 retrieval latency (warm embedding model), indexing wall time and database size, process peak RSS, CPU time, VRAM (rocm-smi sampling), authorization violations (every returned chunk's version must be active and current), provenance violations (returned chunk must resolve; KAG graph edge chunk must belong to its document and contain the entity name for `span`-kind edges). Breakdowns: clause category, question type, composed cross-document. Diagnostics at pool stage and final-12 stage: document-level miss (gold document absent from the list), chunk-level miss (document present, gold chunk absent), ranking miss (in pool, not in 12).

## Decision rules
1. One pre-specified primary test: **K30 vs A30 on all-spans@12 over the 23 primary questions**; exact two-sided McNemar, with exact (Clopper-Pearson) interval on the gain share and a paired bootstrap interval on the difference. Practical threshold: net gain >= 3 answerable questions.
2. Exploratory comparisons (A60 vs A30, K60 vs K30, K60 vs A60, composed cross-document set) are descriptive; Holm-adjusted across the exploratory family; none can promote anything.
3. With 23 questions a two-sided p < 0.05 requires at least 6 gained with 0 lost; fewer discordant pairs cannot be significant. A non-significant result is reported as **inconclusive**, never as equivalence.
4. Any authorization or provenance violation blocks any positive recommendation.
5. The outcome can only be a recommendation about what to build next. It cannot enable KAG-lite in production.
6. Questions are clustered by contract; intervals are optimistic. A gain concentrated in one clause category or on KAG-active questions only is reported as such.

## Budget and controls
Additional Ollama (GPU) time <= 60 min (ledger `~/docket-ea2/gpu_ledger.json`, hard stop 3300 s). No downloads, no qwen3:8b, no reranker in E-A2, no real personal libraries. Scratch only under `~/docket-ea2` (`DOCKET_DATA_DIR` guard).
