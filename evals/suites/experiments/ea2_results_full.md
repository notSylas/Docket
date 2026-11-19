# E-A2 results: CUAD-200 library (200 documents, 5551 chunks)

Questions: primary 23, composed cross-document 9. Excluded as unreachable (gold span not in a chunk of its gold document): none.

## Failure decomposition, Primary (n = 23)

| outcome | A30 (pool 30) | A60 (pool 60) |
|---|---|---|
| success: all spans in final 12 | 16 | 14 |
| ranking miss: all spans in the pool, not all in final 12 | 3 | 7 |
| document-level candidate miss: a gold document absent from the pool | 0 | 0 |
| chunk-level candidate miss: gold document present, gold chunk absent from the pool | 4 | 2 |

## Failure decomposition, Composed cross-document (exploratory) (n = 9)

| outcome | A30 (pool 30) | A60 (pool 60) |
|---|---|---|
| success: all spans in final 12 | 1 | 4 |
| ranking miss: all spans in the pool, not all in final 12 | 4 | 4 |
| document-level candidate miss: a gold document absent from the pool | 0 | 0 |
| chunk-level candidate miss: gold document present, gold chunk absent from the pool | 4 | 1 |

## Candidate-pool evidence recall (fused top-N list, document-aware)

| set | n | pool 30: all spans | pool 30: span recall | pool 60: all spans | pool 60: span recall |
|---|---|---|---|---|---|
| primary | 23 | 0.826 | 0.826 | 0.913 | 0.913 |
| composed | 9 | 0.556 | 0.778 | 0.889 | 0.944 |

## Arm metrics, Primary (means; all@12 is the primary endpoint)

| arm | n | recall@5 | recall@10 | recall@12 | all@12 | mrr | ndcg@10 | src_precision@12 | top1_gold_doc |
|---|---|---|---|---|---|---|---|---|---|
| A30 | 23 | 0.478 | 0.609 | 0.696 | 0.696 | 0.220 | 0.306 | 0.862 | 1.000 |
| K30 | 23 | 0.739 | 0.913 | 0.913 | 0.913 | 0.454 | 0.563 | 0.899 | 1.000 |
| A60 | 23 | 0.478 | 0.565 | 0.609 | 0.609 | 0.216 | 0.296 | 0.884 | 1.000 |
| K60 | 23 | 0.739 | 0.913 | 0.913 | 0.913 | 0.438 | 0.549 | 0.913 | 1.000 |
| A30@kagindex (control) | 23 | 0.478 | 0.565 | 0.696 | 0.696 | 0.225 | 0.297 | 0.862 | 1.000 |

## Arm metrics, Composed cross-document (exploratory) (means; all@12 is the primary endpoint)

| arm | n | recall@5 | recall@10 | recall@12 | all@12 | mrr | ndcg@10 | src_precision@12 | top1_gold_doc |
|---|---|---|---|---|---|---|---|---|---|
| A30 | 9 | 0.278 | 0.444 | 0.444 | 0.111 | 0.400 | 0.487 | 0.741 | 0.778 |
| K30 | 9 | 0.278 | 0.444 | 0.444 | 0.111 | 0.402 | 0.489 | 0.750 | 0.778 |
| A60 | 9 | 0.278 | 0.556 | 0.667 | 0.444 | 0.415 | 0.455 | 0.778 | 0.778 |
| K60 | 9 | 0.278 | 0.556 | 0.667 | 0.444 | 0.415 | 0.455 | 0.778 | 0.778 |
| A30@kagindex (control) | 9 | 0.278 | 0.444 | 0.444 | 0.111 | 0.402 | 0.489 | 0.750 | 0.778 |

## Paired comparisons on all-required-spans@12

Gained = first arm fails, second passes. Exact two-sided McNemar; Holm correction over the 5 exploratory tests only (the primary test is pre-specified and not adjusted). CI(delta) paired bootstrap; CI(gain share) Clopper-Pearson on gained/(gained+lost).

| comparison | n | gained | lost | net | raw p | Holm p | delta | CI(delta) | CI(gain share) | net >= 3 |
|---|---|---|---|---|---|---|---|---|---|---|
| **PRIMARY** K30 vs A30, primary set | 23 | 5 | 0 | +5 | 0.0625 | pre-specified | +0.217 | [+0.043, +0.391] | [0.48, 1.00] | yes |
| A60 vs A30, primary | 23 | 0 | 2 | -2 | 0.5000 | 1.000 | -0.087 | [-0.217, +0.000] | [0.00, 0.84] | no |
| K60 vs K30, primary | 23 | 0 | 0 | +0 | 1.0000 | 1.000 | +0.000 | [+0.000, +0.000] | n/a | no |
| K60 vs A60, primary | 23 | 7 | 0 | +7 | 0.0156 | 0.078 | +0.304 | [+0.130, +0.522] | [0.59, 1.00] | yes |
| K30 vs A30, composed cross-doc | 9 | 0 | 0 | +0 | 1.0000 | 1.000 | +0.000 | [+0.000, +0.000] | n/a | no |
| K30 vs A30, primary + composed | 32 | 5 | 0 | +5 | 0.0625 | 0.250 | +0.156 | [+0.031, +0.281] | [0.48, 1.00] | yes |
| control: A30 on KAG index vs A30 on base index | 23 | 0 | 0 | +0 | 1.0000 | control | +0.000 | [+0.000, +0.000] | n/a | no |

Post-hoc, not pre-registered and not Holm-adjusted: A60 vs A30 on the 9 composed cross-document questions: gained 3, lost 0, raw exact p = 0.2500.

A30 failure class of the questions KAG-lite fixed: cuad-govlaw-bloomenergycorp: chunk-level candidate miss, cuad-govlaw-pfhospitalitygroupinc: ranking miss, cuad-effdate-westpharmaceuticalservicesinc: ranking miss, cuad-tfc-netgearinc: chunk-level candidate miss, cuad-auditrights-westpharmaceuticalservicesinc: chunk-level candidate miss.

Power note: with n = 23 a two-sided p < 0.05 needs at least 6 gained and 0 lost. A non-significant result here is inconclusive, not evidence of equivalence.

## K30 vs A30 by clause category and question type (all@12 gained / lost / n)

| group | n | A30 pass | K30 pass | gained | lost |
|---|---|---|---|---|---|
| composed: antiassignment | 1 | 0 | 0 | 0 | 0 |
| composed: effdate | 1 | 0 | 0 | 0 | 0 |
| composed: exclusivity | 1 | 0 | 0 | 0 | 0 |
| composed: expdate | 1 | 1 | 1 | 0 | 0 |
| composed: govlaw | 2 | 0 | 0 | 0 | 0 |
| composed: parties | 1 | 0 | 0 | 0 | 0 |
| composed: renewal | 1 | 0 | 0 | 0 | 0 |
| composed: tfc | 1 | 0 | 0 | 0 | 0 |
| primary: antiassignment | 2 | 2 | 2 | 0 | 0 |
| primary: auditrights | 1 | 0 | 1 | 1 | 0 |
| primary: cap | 1 | 1 | 1 | 0 | 0 |
| primary: effdate | 2 | 1 | 2 | 1 | 0 |
| primary: exclusivity | 2 | 2 | 2 | 0 | 0 |
| primary: expdate | 2 | 1 | 1 | 0 | 0 |
| primary: govlaw | 4 | 2 | 4 | 2 | 0 |
| primary: insurance | 1 | 1 | 1 | 0 | 0 |
| primary: noncompete | 1 | 1 | 1 | 0 | 0 |
| primary: parties | 2 | 1 | 1 | 0 | 0 |
| primary: renewal | 2 | 2 | 2 | 0 | 0 |
| primary: tfc | 3 | 2 | 3 | 1 | 0 |

- primary type `single_fact`: n 13, gained 3, lost 0
- primary type `numeric`: n 10, gained 2, lost 0

## KAG-lite plan behaviour (K30)

- Plan active on 23/32 questions (23/23 primary, 0/9 composed).
- Of active plans, the narrowed document set contains every gold document on 23/23 and equals the gold set on 21/23.
- Final-12 differs from A30 on 32 questions.
- Inactive reasons: named entities share no document: 9

Gains and losses are concentrated where the plan is active: active: gained 5, lost 0, inactive: gained 0, lost 0.

## Per-question gains and regressions (all@12)

****PRIMARY** K30 vs A30, primary set** gained 5: cuad-govlaw-bloomenergycorp, cuad-govlaw-pfhospitalitygroupinc, cuad-effdate-westpharmaceuticalservicesinc, cuad-tfc-netgearinc, cuad-auditrights-westpharmaceuticalservicesinc
lost 0: none

**A60 vs A30, primary** gained 0: none
lost 2: cuad-govlaw-zogenixinc, cuad-cap-quantumgroupincfl

**K60 vs K30, primary** gained 0: none
lost 0: none

**K60 vs A60, primary** gained 7: cuad-govlaw-zogenixinc, cuad-govlaw-bloomenergycorp, cuad-govlaw-pfhospitalitygroupinc, cuad-effdate-westpharmaceuticalservicesinc, cuad-tfc-netgearinc, cuad-cap-quantumgroupincfl, cuad-auditrights-westpharmaceuticalservicesinc
lost 0: none

**K30 vs A30, composed cross-doc** gained 0: none
lost 0: none

**K30 vs A30, primary + composed** gained 5: cuad-govlaw-bloomenergycorp, cuad-govlaw-pfhospitalitygroupinc, cuad-effdate-westpharmaceuticalservicesinc, cuad-tfc-netgearinc, cuad-auditrights-westpharmaceuticalservicesinc
lost 0: none

**control: A30 on KAG index vs A30 on base index**: no differences.

## Authorization and provenance checks

- Chunks returned from a non-active or non-current version, summed over all questions per arm: base:A30: 0, base:A60: 0, kag:A30: 0, kag:A60: 0, kag:K30: 0, kag:K60: 0
- Baseline additivity (compared by chunk text, since chunk ids differ between ingests): baseline retrieval on the KAG-built index returns the same final-12 set as on the baseline index for 27/32 questions and the same order for 18/32; all-spans@12 outcomes are identical (control row above).
- Ingest-to-ingest noise floor (a second, independent baseline ingest vs the first baseline ingest, same queries): same final-12 set on 30/32, same order on 24/32. Compare with the KAG-built index above: differences of that size are ingest/embedding nondeterminism, not an effect of building the graph.
- Graph: 200 documents, 682 entities, 720 entity edges ({'span': 622, 'none': 98}), 8987 clause edges, 0 orphan entities.
- Graph provenance violations: {'edge_chunk_missing': 0, 'edge_chunk_other_version': 0, 'span_out_of_range': 0, 'span_slice_empty': 0, 'clause_chunk_missing': 0, 'clause_chunk_other_version': 0}
- Revocation/supersession cannot be exercised on this library (one version per document, all sources active); covered by existing tests, not by E-A2.

## Latency (warm embedding model; per question)

| step | p50 | p95 | mean |
|---|---|---|---|
| A30: production call (pool 30, final 12) | 0.044s | 0.055s | 0.045s |
| A60: pool 60, final 12 | 0.047s | 0.054s | 0.048s |
| K30: production call + KAG scoping | 0.084s | 0.096s | 0.076s |
| K30: KAG extra only | 0.040s | 0.047s | 0.030s |
| K60: pool 60 + KAG scoping | 0.089s | 0.095s | 0.080s |

## Indexing overhead and resources

| item | baseline index | KAG index | note |
|---|---|---|---|
| ingest wall time (s) | 629.5 | 674.9 | single run each, no repeat; CPU-bound Docling parse dominates |
| CPU user+sys (s) | 6026.4 | 6359.1 | includes parse worker processes |
| embedding (Ollama) seconds | 154.3 | 154.2 | GPU time |
| SQLite file (MB) | 47.6 | 51.2 | graph tables live here |
| chunks | 5551 | 5551 | |
| data directory (MB) | 124.5 | 128.0 | includes vectors, FTS, evidence store |
| peak RSS parent / children (MB) | 1539.4 / 5389.9 | 1578.6 / 6127.5 | children = largest single child process |
| VRAM peak / base (GiB) | 3.50 / 0.83 | 3.67 / 3.34 | embedding model only |

Query phase: peak RSS 860 MB, VRAM peak 3.45 GiB (base 3.45), embedding GPU seconds 5.4.

Cumulative additional GPU time (Ollama embedding): 472 s of the 3600 s allowance.
