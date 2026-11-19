# E-A1 pre-registration (written before any run)

Date: 2026-11-19. Branch `e-a1-retrieval-ladder` (from `rust-app` 5be01a6). Retrieval only. Product code unchanged.

## Question
Does reranking the existing fused top-30 improve the 12 chunks Docket would send to the answer model, and do deterministic index-prefix components or KAG-lite change the candidate/selection quality?

## Arms (identical queries, identical candidate pool for rerank arms)
- **A** production hybrid: FTS5 + vector, RRF, pool_k=30 per leg, fused list cut to 12 (verified equal to `hybrid_search(top_k=12, pool_k=30)`).
- **B** prefix ablations, each a separate re-embedded + re-FTS'd index of the same chunks: `no_prefix`, `file_only`, `heading_only`, `no_context_line`. Control `full_reindexed` = production prefix rebuilt through the same reindex path (must equal A; checks the method).
- **C** A's fused top-30 re-ordered by the existing Ollama pointwise yes/no reranker (qwen3:14b; qwen3:8b used in E4 is not installed and is not downloaded), first 12 kept.
- **D** A's fused top-30 re-ordered by `BAAI/bge-reranker-base` (cross-encoder), first 12 kept.
- **E** A vs A + KAG-lite soft scoping (production `QueryService._kag_scope`, `DOCKET_KAG_SCOPING=on` at ingest), first 12 kept.
No arm is combined with another.

## Data roles (fixed now)
- **dev** (selection): extended[split=dev], G2-tarnwick, G1[split=dev], G2-brindle, gold-cuad. Answerable questions with gold spans, follow_up excluded.
- **heldout** (confirmation, not viewed during dev analysis): extended[split=test], G1[split=test], G4-adversarial, G4-hostile, G6, gold-cuad-scale. Caveats: G4/G6 are different corpora (independent); extended/G1 test rows share a corpus with dev; cuad-scale shares the 12 contracts with gold-cuad (questions differ) so it is a weaker confirmation. G6 was used heavily in earlier unrelated work.
- **guard** (regression only, never pooled): gold.yaml.
- MuSiQue and FinQA are excluded: their corpora are not present locally and downloads are limited to evaluation models.

## Endpoints
Primary: all-required-spans Recall@12 (binary per question). Secondary: any-span@5/10/12, span-level Recall@5/10/12, MRR, nDCG@10 (graded by spans per chunk, ideal taken within the 30-pool), top-1 source correctness, source precision@12. Candidate-generation failures (gold not in 30-pool) are reported separately from ranking failures (in pool, not in 12). Latency by phase, peak RAM, VRAM, load time.

## Decision rules
1. Practical threshold: net gain of **>= 3** answerable questions on pooled dev primary endpoint vs A.
2. Exact two-sided McNemar on discordant pairs; **Holm** correction over the 7 comparisons (4 prefix variants, C, D, E); actual raw and adjusted p reported; 95% intervals: paired bootstrap on the difference and Clopper-Pearson on the share of discordant pairs that are gains.
3. No scope violation (every returned id must be in A's authorized pool; rerankers only reorder) and no citation-identity change (ids and chunk text unchanged).
4. No regression on the guard set (>0 net lost on gold.yaml blocks promotion).
5. An arm is **promoted to held-out** only if rules 1, 3, 4 hold and Holm-adjusted p < 0.05. At most two arms are promoted; each is run on held-out once, with no tuning. Arms that fail are not run on held-out.
6. **Confirmed** only if held-out net gain >= 2 with gains > losses and no guard/scope regression. Otherwise "collect more evidence". A dev p-value below 0.05 alone is never a win. Held-out n is small (about 80); a non-significant held-out result is reported as inconclusive, not as failure or success.
7. Per-set and per-corpus net changes are reported; a gain concentrated in one corpus is flagged as non-general.
8. Questions are not independent (shared documents/corpora); intervals are therefore optimistic. Stated in the report.

## Budget
Cumulative Ollama (GPU) time <= 60 min, tracked in `~/docket-ea1/gpu_ledger.json`; hard stop at 3300 s. Cross-encoder runs on CPU (torch build in the backend venv is CUDA-only, no ROCm; verified). No generation benchmark other than the qwen3 rerank arm.

## Isolation
Scratch only under `~/docket-ea1` (`DOCKET_DATA_DIR` guard). Cross-encoder uses the already-installed `torch` and `transformers` of the backend venv; nothing is installed and `pyproject.toml` is unchanged. Model weights cached in `~/docket-ea1/hf`.
