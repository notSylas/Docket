# E-A1 results: retrieval-only ladder (2026-11-19)

Branch `e-a1-retrieval-ladder` (from `rust-app` 5be01a6). Retrieval only; product code, schemas and protocol untouched. Pre-registration (`ea1_preregistration.md`) was committed before any run. Full tables: `ea1_results_dev_full.md`.

## Verdict

**Retain the baseline. Promote no arm. Collect more evidence.** No arm met the pre-registered promotion rule on the dev sets, so no arm was run on the held-out sets (held-out data was never retrieved or viewed). Nothing here is a statement of end-to-end answer accuracy.

## Measured results (140 answerable dev questions; 5 sets; primary endpoint all-required-spans@12)

Baseline A: 106/140 (75.7%). Of the 34 failures, **19 are ranking failures** (all spans in the 30-pool, not in the final 12; ceiling for any reranker) and **15 are candidate-generation failures** (some span not in the 30-pool; unfixable by reranking). Median depth of the ranking failures in the pool: position 18 (range 13 to 30; 8 sit at positions 13 to 15).

| Arm | gained | lost | net | raw p (exact McNemar) | Holm p (7 tests) | delta, 95% CI | meets net >= 3 and Holm < 0.05 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Control: A second retrieval call (noise) | 0 | 0 | 0 | 1.0 | n/a | 0 | n/a |
| Control: production prefix rebuilt via reindex | 1 | 1 | 0 | 1.0 | n/a | 0 [-0.021, +0.021] | n/a |
| B no_prefix | 3 | 34 | -31 | <0.0001 | <0.0001 | -0.221 [-0.300, -0.150] | no (worse) |
| B file_only | 2 | 22 | -20 | <0.0001 | 0.0002 | -0.143 [-0.207, -0.079] | no (worse) |
| B heading_only (drops file name) | 7 | 8 | -1 | 1.0 | 1.0 | -0.007 [-0.064, +0.050] | no |
| B no_context_line (drops spreadsheet fiscal-context line) | 1 | 23 | -22 | <0.0001 | <0.0001 | -0.157 [-0.221, -0.093] | no (worse) |
| C qwen3:14b LLM rerank | 10 | 10 | 0 | 1.0 | 1.0 | 0.000 [-0.064, +0.064] | no |
| D bge-reranker-base cross-encoder | 9 | 19 | -10 | 0.087 | 0.349 | -0.071 [-0.143, 0.000] | no |
| E KAG-lite on | 4 | 0 | +4 | 0.125 | 0.375 | +0.029 [+0.007, +0.057] | net yes, p no |

Secondary metrics (means; full table in the full file):

| Arm | recall@5 | recall@12 | any@12 | MRR | nDCG@10 | source precision@12 | top-1 in gold doc |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A | 0.628 | 0.832 | 0.914 | 0.582 | 0.636 | 0.746 | 0.800 |
| C LLM rerank | 0.760 | 0.849 | 0.936 | 0.688 | 0.724 | **0.604** | **0.707** |
| D cross-encoder | 0.616 | 0.769 | 0.843 | 0.589 | 0.619 | 0.705 | 0.736 |
| E KAG-lite | 0.685 | 0.861 | 0.943 | 0.625 | 0.677 | 0.749 | 0.800 |

Latency and resources (this machine: RX 9070 XT 16 GB, 32 CPU threads, qwen3:14b resident):

| Item | p50 | p95 | Note |
| --- | --- | --- | --- |
| Hybrid retrieval, pool 30 | 0.022 s | 0.028 s | warm embedding model |
| KAG-lite scoping, extra | 0.001 s | 0.028 s | plan active on 23 of 140 questions |
| C qwen3:14b rerank of 30 chunks | 3.17 s | 4.98 s | 30 sequential Ollama calls; first-call load 3.3 s; 463.8 s GPU for 140 questions |
| D cross-encoder rerank of 30 chunks | 0.57 s | 1.87 s | CPU, fp32, batch 16, max length 512; load 1.4 s; peak RSS 2155 MB |
| Indexing | none for rerankers (query-time only); prefix variants cost a full re-embed (about 1 s on these corpora); CUAD PDF ingest 438 s wall (Docling, CPU) |
| VRAM | 13.6 GiB of 16 GiB in use with qwen3:14b plus the embedding model resident (rocm-smi), about 2.4 GiB free |

Budget: **635 s of the 3,600 s GPU allowance** (Ollama embedding and generation time, `~/docket-ea1/gpu_ledger.json`).

## Cross-encoder facts (verified, not assumed)

`BAAI/bge-reranker-base`, revision `2cfc18c9415c912f9d8155881c133215df768a70`, MIT licence (HF model card), 278M parameters, safetensors 1.11 GB (the only download; cached in `~/docket-ea1/hf`). Run with the `torch 2.14.0+cu130` and `transformers 5.17.0` already in the backend venv: nothing installed, `pyproject.toml` untouched. **No GPU run:** that torch is a CUDA 13 build and `torch.cuda.is_available()` is False on this AMD machine; ROCm execution was not tested (it would need a ROCm torch wheel). CPU latency is already small (0.57 s p50), so GPU is not the limiting issue.

## Interpretation

1. **The shipped prefix is doing real work.** Every ablation that removes file name, heading path or the spreadsheet fiscal-context line loses 1 to 31 questions; only dropping the file name alone is neutral (-1, not significant). That validates, and does not improve, arm A. No richer prefix was tested (the pre-registered B arm was an ablation).
2. **The qwen3:14b reranker moves evidence up but not into the final 12 more often.** Recall@5 +13 points, MRR 0.58 to 0.69, nDCG@10 0.64 to 0.72, but the final-12 set changes only on 20 questions, 10 gained and 10 lost. It also lowers source precision@12 (0.746 to 0.604) and top-1-in-gold-document (0.80 to 0.71): a per-passage yes/no judge rates passages from other fiscal years or files that look answer-bearing above the rows a multi-row question needs. In lost questions the required chunk fell from A rank 1 to 5 to reranked rank 13 to 29, replaced by off-document chunks (3 to 11 off-document chunks in the new top 12 on G1/G2 numeric questions). This is consistent with E4 (14b worse than 8b); qwen3:8b is not installed and was not tested, so these results do not rule it out.
3. **The cross-encoder is not better than baseline here.** Net -10 (raw p 0.087, not significant, Holm 0.349), concentrated on numeric spreadsheet and multi-document questions where it dropped needed row chunks. It is cheap on CPU, but a general passage-ranking model is a poor fit to table-row chunks with structural prefixes. Nothing was tuned.
4. **KAG-lite is the only arm with a clean direction but too little data.** 4 gained, 0 lost, all four on CUAD (KAG plan active on 23 of 140 questions; it never fires on the synthetic spreadsheet sets). Net +4 meets the practical threshold; raw p 0.125 and Holm 0.375 do not meet significance, and four discordant pairs cannot. The gain-share confidence interval [0.40, 1.00] is the honest statement. It is consistent with the earlier CUAD KAG measurements (end-to-end, model-judged) but is not an independent confirmation.
5. **Most of the remaining failures are not ranking.** 15 of 34 baseline failures are candidate-generation failures; a reranker over the same pool cannot touch them.

## Failure-case notes

- Lost by C and D are dominated by `numeric` and `multi_doc` questions whose answer needs several spreadsheet rows or sheets (cotton year-on-year percentage, jun-jul totals, H1 sums, Q2 budget shortfall). Per-passage relevance scoring cannot see that a set of passages is needed together.
- Gained by C, D, and the best ablations overlap on the same few questions (`g1-cotton-fy-variance`, `g2b-amb-q4-silk`, `sx-der-total-spend-sep`), which look order-sensitive near the 12-chunk boundary rather than method-sensitive. `B:full_reindexed` swaps one pass for one failure with no change in method, showing the boundary instability.
- Candidate-generation failures are common in cross-document cases; no experiment arm addressed them.

## Limitations (important)

- **Corpora are tiny.** The synthetic corpora have 64 and 92 chunks; a 30-chunk pool is a third to a half of the corpus, so these results do not show how any arm behaves in a library of thousands of chunks. CUAD is 12 contracts. Scale behaviour is untested.
- Questions share documents; effective sample size is below 140, so intervals are optimistic. Differences of 1 to 3 questions are within the instability seen between identical configurations.
- The metric is "gold span text present in a chunk"; it measures retrieval, not answer correctness, and uses no human labels.
- Retrieval ignores follow-up rewriting, named-file scope signals and the doc-layer; the production fast path may differ (KAG in production is skipped when a file is named).
- No revoked or superseded versions exist in these corpora, so version/source correctness is only measured as "chunk from a gold document"; supersession and revocation were not exercised.
- Final-cut 12 is the pre-registered setting. The LLM reranker's recall@5 and MRR gains might matter if the context were trimmed to 5 to 8 chunks; that was not tested and must not be inferred as a win.
- Held-out sets were not touched (no arm met the promotion rule), so "confirmation on held-out" has not happened for any arm.
- Prefix variants change only the vector and FTS text; `Chunk.text` and citations are unchanged.

## Recommendation

1. **Retain baseline A** (hybrid + deterministic prefix + pool 30 / send 12). No production change.
2. **Do not promote either reranker** on this evidence. If reranking is revisited, test (a) qwen3:8b on the same harness, (b) a final cut smaller than 12, and (c) a score fusion (blend rerank rank with RRF) that cannot demote the top RRF results; all on dev first, with this pre-registration copied forward.
3. **Collect more evidence for KAG-lite**, on a larger library (CUAD 200 contracts already built in `~/docket-scale/libs`, public) and on a non-contract corpus where the plan fires; this also tests scale for every arm, the largest gap in this experiment.
4. Human labels remain the gate for any correctness claim (`ea1_human_label_protocol.md`; 0 of 80 labelled).

## Reproduce

```sh
cd <repo>/evals/suites/experiments
export DOCKET_DATA_DIR=$HOME/docket-ea1/tmp-home   # scratch guard; scripts refuse anything outside $HOME/docket-ea1
PY=<backend venv>/bin/python; export PYTHONPATH=<repo>/backend/src
$PY ea1_collect.py --role dev --out $HOME/docket-ea1/out/collect-dev.json
$PY ea1_rerank.py  --mode llm --collect $HOME/docket-ea1/out/collect-dev.json --out $HOME/docket-ea1/out/rerank-llm-dev.json
HF_HOME=$HOME/docket-ea1/hf $PY ea1_rerank.py --mode ce --collect $HOME/docket-ea1/out/collect-dev.json --out $HOME/docket-ea1/out/rerank-ce-dev.json
$PY ea1_report.py --collect ... --llm ... --ce ... --md report-dev.md
```
Settings: embed `qwen3-embedding:0.6b`, answer model unused, pool 30 per leg, RRF k default, final 12, `DOCKET_KAG_SCOPING=on` at ingest only. Dev sets: extended[dev], G2-tarnwick, G1[dev], G2-brindle, gold-cuad. Held-out (untouched): extended[test], G1[test], G4-adversarial, G4-hostile, G6, cuad-scale. Guard (not run): gold.yaml. Raw candidate and score files (19 MB) stay in `~/docket-ea1/out`, outside Git.

## Impact of integrating a reranker later (analysis, not implemented)

| Area | Impact and requirement |
| --- | --- |
| **R1 cancellation** | A reranker adds a model phase of 0.6 s (CPU cross-encoder) to 3 s+ (LLM, 30 sequential calls) before generation. It must run under the existing task supervisor with a cancel check between calls or batches (batch 16 is about 0.3 s on CPU); the LLM path must abort in-flight Ollama requests the way generation does, and `inference_stopped` must stay `unverified` for it. Stop must still reach "cancelled" in tens of milliseconds. |
| **R2a status/health** | New dependency state: cross-encoder weights present and loadable (1.1 GB), or the LLM reranker's model resident. It needs a health check, a status-plane phase value (additive, `status.v2` consumers must tolerate unknown phases) and fail-open to baseline order on any reranker failure, with the degradation visible rather than silent. Extra 2.2 GB RSS in the worker for the cross-encoder; the LLM path competes for the 2.4 GiB VRAM headroom (embedding and answer models must not be evicted). |
| **R2b evidence authorization** | Unaffected if the reranker only re-orders ids already returned by the scoped, current-version search: verified here for both arms (0 ids outside the pool, 0 text differences). Grants are still issued only for versions actually cited at answer completion; the reranker score must not widen the grant set or be exposed as evidence. |
| **Citations / protocol** | No new fields are needed; rerank scores stay internal. Any user-visible indicator would need an additive Rust field, which this plan does not require. |
| **C4–C6 desktop** | No change to `app/docket-app`, daemon routes or schemas. Only a possible later status-chip phase label needs coordination with Codex, and only if shown. |
| **Distribution** | Weights (1.1 GB) would have to be shipped or fetched for the `pipx` build; `torch` and `transformers` are already transitive dependencies but the pinned versions and CPU-only wheels would need to be confirmed. |

## Cleanup state

Only `~/docket-ea1` was written to (scratch indexes 201 MB, outputs 19 MB, model cache 1.1 GB). Nothing under the user's real data, `~/.local/share/docket`, or either Codex worktree was touched. The scratch indexes and model cache are kept so a held-out run or rerun is possible; remove with `rm -rf ~/docket-ea1/data ~/docket-ea1/hf` when no longer needed.
