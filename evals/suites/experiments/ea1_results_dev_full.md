# E-A1 results (dev role): 140 answerable questions

Sets: cuad (28), g1-dev (40), g2b (15), ext-dev (36), g2t (21)

## Arm A failure decomposition (all-required-spans @12)

| outcome | questions | share |
|---|---|---|
| all spans in final 12 | 106 | 75.7% |
| **ranking failure** (all spans in the 30-pool, not all in 12): a reranker can fix these | 19 | 13.6% |
| **candidate-generation failure** (some span absent from the 30-pool): no reranker can fix | 15 | 10.7% |

Reranker ceiling on this set: at most +19 questions.

## Results by arm (means over questions; all@12 is the primary endpoint)

| arm | n | recall@5 | recall@10 | recall@12 | any@12 | all@12 | mrr | ndcg@10 | src_precision@12 | top1_in_gold_doc |
|---|---|---|---|---|---|---|---|---|---|---|
| A | 140 | 0.628 | 0.807 | 0.832 | 0.914 | 0.757 | 0.582 | 0.636 | 0.746 | 0.800 |
| A_repeat (noise) | 140 | 0.628 | 0.807 | 0.832 | 0.914 | 0.757 | 0.584 | 0.637 | 0.746 | 0.800 |
| B:full_reindexed (control) | 140 | 0.624 | 0.803 | 0.830 | 0.914 | 0.757 | 0.582 | 0.632 | 0.743 | 0.800 |
| B:no_prefix | 140 | 0.410 | 0.580 | 0.623 | 0.721 | 0.536 | 0.322 | 0.404 | 0.585 | 0.650 |
| B:file_only | 140 | 0.506 | 0.656 | 0.712 | 0.814 | 0.614 | 0.422 | 0.493 | 0.713 | 0.814 |
| B:heading_only | 140 | 0.643 | 0.775 | 0.821 | 0.907 | 0.750 | 0.607 | 0.640 | 0.713 | 0.793 |
| B:no_context_line | 140 | 0.476 | 0.662 | 0.706 | 0.821 | 0.600 | 0.409 | 0.484 | 0.717 | 0.807 |
| C:llm | 140 | 0.760 | 0.827 | 0.849 | 0.936 | 0.757 | 0.688 | 0.724 | 0.604 | 0.707 |
| D:ce | 140 | 0.616 | 0.735 | 0.769 | 0.843 | 0.686 | 0.589 | 0.619 | 0.705 | 0.736 |
| E:kag | 140 | 0.685 | 0.843 | 0.861 | 0.943 | 0.786 | 0.625 | 0.677 | 0.749 | 0.800 |

## Paired comparison vs A on all-required-spans@12

Gained = A fails, arm passes; lost = A passes, arm fails. Raw p is exact two-sided McNemar; Holm is over the 7 pre-registered comparisons only. CI(delta): paired bootstrap 95% on the pass-rate difference. CI(gain share): Clopper-Pearson 95% on gained/(gained+lost).

| arm | gained | lost | net | unchanged | raw p | Holm p | delta | CI(delta) | CI(gain share) | meets net>=3 |
|---|---|---|---|---|---|---|---|---|---|---|
| A_repeat (noise) | 0 | 0 | +0 | 140 | 1.0000 | n/a (control) | +0.000 | [+0.000, +0.000] | n/a | no |
| B:full_reindexed (control) | 1 | 1 | +0 | 138 | 1.0000 | n/a (control) | +0.000 | [-0.021, +0.021] | [0.01, 0.99] | no |
| B:no_prefix | 3 | 34 | -31 | 103 | 0.0000 | 0.0000 | -0.221 | [-0.300, -0.150] | [0.02, 0.22] | no |
| B:file_only | 2 | 22 | -20 | 116 | 0.0000 | 0.0002 | -0.143 | [-0.207, -0.079] | [0.01, 0.27] | no |
| B:heading_only | 7 | 8 | -1 | 125 | 1.0000 | 1.0000 | -0.007 | [-0.064, +0.050] | [0.21, 0.73] | no |
| B:no_context_line | 1 | 23 | -22 | 116 | 0.0000 | 0.0000 | -0.157 | [-0.221, -0.093] | [0.00, 0.21] | no |
| C:llm | 10 | 10 | +0 | 120 | 1.0000 | 1.0000 | +0.000 | [-0.064, +0.064] | [0.27, 0.73] | no |
| D:ce | 9 | 19 | -10 | 112 | 0.0872 | 0.3486 | -0.071 | [-0.143, +0.000] | [0.16, 0.52] | no |
| E:kag | 4 | 0 | +4 | 136 | 0.1250 | 0.3750 | +0.029 | [+0.007, +0.057] | [0.40, 1.00] | yes |

## Net change vs A by question set (all@12: gained / lost)

| set | n | A_repeat (noise) | B:full_reindexed (control) | B:no_prefix | B:file_only | B:heading_only | B:no_context_line | C:llm | D:ce | E:kag |
|---|---|---|---|---|---|---|---|---|---|---|
| cuad | 28 | 0 / 0 | 0 / 0 | 0 / 3 | 0 / 0 | 1 / 4 | 0 / 0 | 4 / 0 | 1 / 2 | 4 / 0 |
| g1-dev | 40 | 0 / 0 | 0 / 1 | 1 / 8 | 1 / 6 | 4 / 0 | 0 / 6 | 2 / 5 | 2 / 7 | 0 / 0 |
| g2b | 15 | 0 / 0 | 1 / 0 | 2 / 2 | 1 / 2 | 1 / 0 | 0 / 2 | 1 / 0 | 2 / 3 | 0 / 0 |
| ext-dev | 36 | 0 / 0 | 0 / 0 | 0 / 15 | 0 / 9 | 1 / 1 | 1 / 10 | 2 / 2 | 2 / 4 | 0 / 0 |
| g2t | 21 | 0 / 0 | 0 / 0 | 0 / 6 | 0 / 5 | 0 / 3 | 0 / 5 | 1 / 3 | 2 / 3 | 0 / 0 |

## Net change vs A by question type (all@12: gained / lost)

| type | n | A_repeat (noise) | B:full_reindexed (control) | B:no_prefix | B:file_only | B:heading_only | B:no_context_line | C:llm | D:ce | E:kag |
|---|---|---|---|---|---|---|---|---|---|---|
| enumeration | 9 | 0 / 0 | 0 / 0 | 1 / 3 | 0 / 2 | 0 / 2 | 0 / 2 | 0 / 0 | 0 / 2 | 0 / 0 |
| multi_doc | 42 | 0 / 0 | 1 / 0 | 1 / 9 | 1 / 6 | 2 / 2 | 0 / 7 | 4 / 3 | 5 / 5 | 0 / 0 |
| numeric | 68 | 0 / 0 | 0 / 1 | 1 / 19 | 1 / 14 | 4 / 1 | 1 / 14 | 5 / 7 | 4 / 10 | 2 / 0 |
| single_fact | 18 | 0 / 0 | 0 / 0 | 0 / 3 | 0 / 0 | 1 / 3 | 0 / 0 | 1 / 0 | 0 / 2 | 2 / 0 |
| table_lookup | 3 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |

## Depth of A ranking failures

For the 19 ranking failures, the deepest required span first appears at pool position (1-based) median 18, range 13 to 30; 8 are within positions 13 to 15.

## What each arm fixed (A ranking failures only) and what it broke

| arm | ranking failures fixed | of | breaks (A pass, arm fail) | candidate-generation failures changed |
|---|---|---|---|---|
| A_repeat (noise) | 0 | 19 | 0 | 0 gained |
| B:full_reindexed (control) | 1 | 19 | 1 | 0 gained |
| B:no_prefix | 2 | 19 | 34 | 1 gained |
| B:file_only | 2 | 19 | 22 | 0 gained |
| B:heading_only | 6 | 19 | 8 | 1 gained |
| B:no_context_line | 1 | 19 | 23 | 0 gained |
| C:llm | 10 | 19 | 10 | 0 gained |
| D:ce | 9 | 19 | 19 | 0 gained |
| E:kag | 3 | 19 | 0 | 1 gained |

## Scope and citation-identity checks

- C:llm: ids outside A's authorized 30-pool: 0; chunk text differing from A's: 0
- D:ce: ids outside A's authorized 30-pool: 0; chunk text differing from A's: 0
- E:kag: KAG plan active on 23/140 questions; final-12 changed on 56; chunks not in A's 30-pool (from scoped search inside authorized versions): 21
- Production call `hybrid_search(top_k=12, pool_k=30)` vs first 12 of the top-30 call: identical order on 97/140, identical set on 132/140 (differences are retrieval nondeterminism between calls; see A_repeat).
- The sources are scoped to the scratch corpus; no revoked or non-current versions exist in these corpora, so this experiment cannot exercise revocation (covered by existing tests, not by E-A1).

## Per-query gains and losses (all@12)

**A_repeat (noise)** gained 0: none
lost 0: none

**B:full_reindexed (control)** gained 1: g2b|g2b-amb-q4-silk
lost 1: g1-dev|g1-silk-avg-2024

**B:no_prefix** gained 3: g1-dev|g1-cotton-fy-variance, g2b|g2b-enum-no-output-months, g2b|g2b-amb-q4-silk
lost 34: cuad|cuad-govlaw-zogenixinc, cuad|cuad-govlaw-pfhospitalitygroupinc, cuad|cuad-antiassignment-tomonlineinc, g1-dev|g1-cotton-jul25-actual, g1-dev|g1-linen-sep25-budget, g1-dev|g1-total-cy2025-excl-memo, g1-dev|g1-total-cy2025-incl-memo, g1-dev|g1-cotton-jan-dec-pct, g1-dev|g1-total-jun-jul-pct, g1-dev|g1-fy2425-q4-revenue, g1-dev|g1-q1-margin-thousands, g2b|g2b-amb-march-total, g2b|g2b-amb-dec-cotton, ext-dev|sx-num-chai-jul25, ext-dev|sx-num-total-jun24, ext-dev|sx-num-mom-sep25-negative, ext-dev|sx-num-budget-chai-jun, ext-dev|sx-der-rusk-q2, ext-dev|sx-der-avg-q1-total, ext-dev|sx-der-diff-aug-jul, ext-dev|sx-der-pct-aug-sep, ext-dev|sx-der-h1-total-trap, ext-dev|sx-der-actual-vs-budget-aug, ext-dev|sx-scope-fy2425-aug-total, ext-dev|sx-scope-budget-aug-total, ext-dev|sx-amb-aug-revenue, ext-dev|sx-amb-jun-total, ext-dev|sx-amb-chai-sep, g2t|g2t-cmp-chai-sep-gap, g2t|g2t-cmp-q2-budget-shortfall, g2t|g2t-tl-masala-ramp, g2t|g2t-enum-fy24-mom-over-4pct, g2t|g2t-enum-masala-over-900, g2t|g2t-amb-july-total

**B:file_only** gained 2: g1-dev|g1-cotton-fy-variance, g2b|g2b-amb-q4-silk
lost 22: g1-dev|g1-cotton-jul25-actual, g1-dev|g1-total-cy2025-excl-memo, g1-dev|g1-total-cy2025-incl-memo, g1-dev|g1-cotton-jan-dec-pct, g1-dev|g1-total-jun-jul-pct, g1-dev|g1-fy2425-q4-revenue, g2b|g2b-amb-march-total, g2b|g2b-amb-dec-cotton, ext-dev|sx-num-chai-jul25, ext-dev|sx-num-total-jun24, ext-dev|sx-num-mom-sep25-negative, ext-dev|sx-der-rusk-q2, ext-dev|sx-der-avg-q1-total, ext-dev|sx-der-diff-aug-jul, ext-dev|sx-der-pct-aug-sep, ext-dev|sx-der-actual-vs-budget-aug, ext-dev|sx-amb-jun-total, g2t|g2t-cmp-chai-sep-gap, g2t|g2t-cmp-q2-budget-shortfall, g2t|g2t-enum-otd-below-target, g2t|g2t-enum-masala-over-900, g2t|g2t-amb-july-total

**B:heading_only** gained 7: cuad|cuad-parties-tomonlineinc, g1-dev|g1-cotton-mar-may25-sum, g1-dev|g1-jul25-variance, g1-dev|g1-cotton-fy-variance, g1-dev|g1-target-vs-2025-pct, g2b|g2b-amb-q4-silk, ext-dev|sx-der-total-spend-sep
lost 8: cuad|cuad-govlaw-zogenixinc, cuad|cuad-govlaw-pfhospitalitygroupinc, cuad|cuad-renewal-gopagecorp, cuad|cuad-antiassignment-tomonlineinc, ext-dev|sx-multi-chai-share, g2t|g2t-tl-masala-ramp, g2t|g2t-enum-masala-over-900, g2t|g2t-dis-q3-target-deck-vs-memo

**B:no_context_line** gained 1: ext-dev|sx-der-total-spend-sep
lost 23: g1-dev|g1-cotton-jul25-actual, g1-dev|g1-total-cy2025-excl-memo, g1-dev|g1-total-cy2025-incl-memo, g1-dev|g1-cotton-jan-dec-pct, g1-dev|g1-total-jun-jul-pct, g1-dev|g1-fy2425-q4-revenue, g2b|g2b-amb-march-total, g2b|g2b-amb-dec-cotton, ext-dev|sx-num-chai-jul25, ext-dev|sx-num-total-jun24, ext-dev|sx-num-mom-sep25-negative, ext-dev|sx-der-rusk-q2, ext-dev|sx-der-avg-q1-total, ext-dev|sx-der-diff-aug-jul, ext-dev|sx-der-pct-aug-sep, ext-dev|sx-der-actual-vs-budget-aug, ext-dev|sx-amb-jun-total, ext-dev|sx-amb-chai-sep, g2t|g2t-cmp-chai-sep-gap, g2t|g2t-cmp-q2-budget-shortfall, g2t|g2t-tl-masala-ramp, g2t|g2t-enum-masala-over-900, g2t|g2t-amb-july-total

**C:llm** gained 10: cuad|cuad-govlaw-bloomenergycorp, cuad|cuad-effdate-westpharmaceuticalservicesinc, cuad|cuad-expdate-zogenixinc, cuad|cuad-cap-quantumgroupincfl, g1-dev|g1-cotton-fy-variance, g1-dev|g1-target-vs-2025-pct, g2b|g2b-amb-q4-silk, ext-dev|sx-der-total-spend-sep, ext-dev|sx-multi-q2-rev-wb-deck, g2t|g2t-dis-q2-revenue-three-sources
lost 10: g1-dev|g1-q2-2025-variance, g1-dev|g1-cotton-jan-dec-pct, g1-dev|g1-total-jun-jul-pct, g1-dev|g1-energy-h1-sum, g1-dev|g1-outlay-lakh, ext-dev|sx-der-rusk-q2, ext-dev|sx-der-growth-q2-yoy, g2t|g2t-cmp-q2-budget-shortfall, g2t|g2t-tl-fy24-peak-trough, g2t|g2t-mis-opex-vs-capex-q2

**D:ce** gained 9: cuad|cuad-effdate-westpharmaceuticalservicesinc, g1-dev|g1-jul25-variance, g1-dev|g1-cotton-fy-variance, g2b|g2b-dis-memo-target-multiple, g2b|g2b-amb-q4-silk, ext-dev|sx-der-total-spend-sep, ext-dev|sx-multi-q2-rev-wb-deck, g2t|g2t-dis-q2-revenue-three-sources, g2t|g2t-dis-memo-cost-ratio-check
lost 19: cuad|cuad-govlaw-pfhospitalitygroupinc, cuad|cuad-exclusivity-papajohnsinternationalinc, g1-dev|g1-linen-h1-2025-sum, g1-dev|g1-total-cy2025-incl-memo, g1-dev|g1-cotton-jan-dec-pct, g1-dev|g1-total-avg-2024, g1-dev|g1-writeoff-notes-only, g1-dev|g1-q3-cost-with-writeoff, g1-dev|g1-q1-cost-ratio, g2b|g2b-cmp-costs-vs-capex-lakh, g2b|g2b-cmp-cost-incl-writeoff, g2b|g2b-tl-defect-below-2pct, ext-dev|sx-num-units-fy2526, ext-dev|sx-der-avg-q1-total, ext-dev|sx-der-h1-total-trap, ext-dev|sx-der-growth-q2-yoy, g2t|g2t-cmp-chai-share-q2, g2t|g2t-tl-opex-trend, g2t|g2t-enum-otd-below-target

**E:kag** gained 4: cuad|cuad-govlaw-bloomenergycorp, cuad|cuad-effdate-westpharmaceuticalservicesinc, cuad|cuad-cap-quantumgroupincfl, cuad|cuad-auditrights-westpharmaceuticalservicesinc
lost 0: none

## Latency and resources

| item | p50 | p95 | mean | note |
|---|---|---|---|---|
| hybrid retrieval (embed + FTS + vector + RRF, pool 30) | 0.022s | 0.028s | 0.023s | warm embedding model |
| KAG-lite scoping (extra) | 0.001s | 0.028s | 0.005s | includes plan + one extra scoped search when active |
| C: qwen3 LLM rerank, 30 chunks | 3.17s | 4.98s | 3.28s | load 3.3s; VRAM peak 13.57 GiB (base 13.51) |
| D: cross-encoder rerank, 30 chunks | 0.57s | 1.87s | 0.81s | load 1.4s; CPU fp32 batch 16 maxlen 512; peak RSS 2155 MB; weights 1082 MiB |

Cross-encoder: BAAI/bge-reranker-base @ 2cfc18c9415c912f9d8155881c133215df768a70, MIT (HF model card), torch 2.14.0+cu130, transformers 5.17.0, 16 CPU threads.

LLM reranker config: {"temperature": 0, "think": false, "num_ctx": 8192, "num_predict": 1, "score": "logsumexp(yes)-logsumexp(no) first token", "prompt": "same as e4_pool_rerank.py"}. Ollama at start:
```
NAME                    ID              SIZE      PROCESSOR    CONTEXT    UNTIL              
qwen3-embedding:0.6b    ac6da0dfba84    2.4 GB    100% GPU     4096       4 minutes from now    

```

## Noise floor

Two independent retrieval calls on the same index differ on 0 questions on the primary endpoint (gained 0, lost 0). Differences of that size between arms are retrieval nondeterminism, not method effects.
