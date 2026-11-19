# E-A4 results: powered independent CUAD confirmation (188 questions, 102 contracts)

Manifest git 0ffda40; library tree sha256 ecd37ee8327e2c4b...; label provenance: CUAD v1 expert annotations (The Atticus Project, CC BY 4.0, master_clauses.csv) mechanically converted to questions and short verbatim spans; NOT reviewed by a Docket human.

## Pre-registered decision

| criterion | met | observed |
|---|---|---|
| C1 question-level exact McNemar p < 0.05 with gains > losses | yes | gained 18, lost 2, p = 0.0004 |
| C2 contract-clustered exact sign-flip p < 0.05 | yes | p = 0.0017 over 17 contracts with a net change |
| C3 practical benefit: net >= max(6, 3% of N) = 6 | yes | net +16 (+8.5%) |
| C4 regression tolerance: losses <= 3 and <= one third of gains | yes | lost 2 |
| C5 replicate ingest pair net >= 3 | yes | gained 19, lost 2, net +17 |
| C6 subgroup guard (no material regression in a user-important subgroup) | yes | no subgroup breached |
| C7 Tier-1-only sensitivity: gains > losses | yes | Tier-1 questions 109: gained 10, lost 1 |
| C8 zero authorization violations and zero graph-provenance violations | yes | authz 0, graph {'kag': 0, 'kag2': 0} |
| C9 KAG extra latency p50 <= 0.1s and p95 <= 0.25s | yes | p50 0.045s, p95 0.055s |
| C10 ingest wall overhead <= 15%, SQLite growth <= 15%, peak RSS growth <= 20% | yes | wall -3.1%, SQLite +8.0%, RSS +1.4% |

**Verdict: CONFIRMED BENEFIT (meets every pre-registered criterion; this is not an enablement decision)**

Interval policy: exact McNemar p and the Clopper-Pearson interval for the gain share decide significance (they agree: the gain-share interval excludes 0.5 iff p < 0.05). The Tango score interval and both bootstraps are reported for the size of the effect; they are asymptotic and can be anti-conservative when gains + losses is small.

| quantity | value |
|---|---|
| paired difference d (K30 - A30, all-spans@12) | +0.0851 (+16 of 188) |
| exact two-sided McNemar p | 0.0004 (mid-p 0.0002, asymptotic McNemar 0.0003) |
| contract-clustered exact sign-flip p | 0.0017 |
| Clopper-Pearson 95% CI, gain share b/(b+c) | [0.683, 0.988] |
| Tango score 95% CI, d | [+0.0434, +0.1373] |
| percentile bootstrap 95% CI, d (question level) | [+0.0426, +0.1330] |
| contract-clustered bootstrap 95% CI, d (sensitivity) | [+0.0372, +0.1376] |

## Arm metrics (means over all questions; pool_* = baseline fused top-30 candidate recall)

| arm | recall@5 | recall@10 | recall@12 | all@12 | mrr | ndcg@10 | src_precision@12 | top1_gold_doc | pool_all | pool_recall |
|---|---|---|---|---|---|---|---|---|---|---|
| A30 baseline (ingest 1) (all@12 103/188, Wilson [0.48, 0.62]) | 0.410 | 0.532 | 0.548 | 0.548 | 0.277 | 0.336 | 0.423 | 0.681 | 0.660 | 0.660 |
| K30 KAG-lite (ingest 1) (all@12 119/188, Wilson [0.56, 0.70]) | 0.489 | 0.612 | 0.633 | 0.633 | 0.326 | 0.393 | 0.457 | 0.654 | 0.660 | 0.660 |
| A30 baseline (ingest 2) (all@12 103/188, Wilson [0.48, 0.62]) | 0.410 | 0.527 | 0.548 | 0.548 | 0.277 | 0.335 | 0.422 | 0.681 | 0.660 | 0.660 |
| K30 KAG-lite (ingest 2) (all@12 120/188, Wilson [0.57, 0.70]) | 0.489 | 0.612 | 0.638 | 0.638 | 0.326 | 0.393 | 0.457 | 0.654 | 0.660 | 0.660 |

## Paired comparisons (all-spans@12)

| comparison | gained | lost | net | exact p |
|---|---|---|---|---|
| **PRIMARY K30 vs A30 (ingest 1)** | 18 | 2 | +16 | 0.0004 |
| replicate K30 vs A30 (ingest 2) | 19 | 2 | +17 | 0.0002 |
| control: baseline on KAG index vs base index | 0 | 0 | +0 | 1.0000 |
| control: baseline ingest 2 vs 1 | 0 | 0 | +0 | 1.0000 |
| cross: K30 (ingest 1) vs A30 (ingest 2) | 18 | 2 | +16 | 0.0004 |
| cross: K30 (ingest 2) vs A30 (ingest 1) | 19 | 2 | +17 | 0.0002 |

## Subgroups, K30 vs A30, ingest 1 (guarded subgroups have n >= 20; categories n >= 15)

| group | n | A30 pass | K30 pass | gained | lost | plan active |
|---|---|---|---|---|---|---|
| style=company_unnamed_dated | 39 | 15 | 14 | 0 | 1 | 3/39 |
| style=exact_filename | 38 | 29 | 31 | 3 | 1 | 29/38 |
| style=named_family | 44 | 26 | 34 | 8 | 0 | 37/44 |
| style=named_plain | 32 | 17 | 24 | 7 | 0 | 29/32 |
| style=title_only | 35 | 16 | 16 | 0 | 0 | 5/35 |
| format=pdf | 43 | 25 | 25 | 0 | 0 | 17/43 |
| format=txt | 145 | 78 | 94 | 18 | 2 | 86/145 |
| tier=1 | 109 | 58 | 67 | 10 | 1 | 58/109 |
| tier=2 | 79 | 45 | 52 | 8 | 1 | 45/79 |
| category=Agreement Date | 17 | 16 | 16 | 0 | 0 | 13/17 |
| category=Anti-Assignment | 24 | 5 | 7 | 2 | 0 | 9/24 |
| category=Audit Rights | 20 | 9 | 14 | 5 | 0 | 10/20 |
| category=Cap On Liability | 1 | 1 | 1 | 0 | 0 | 0/1 |
| category=Effective Date | 20 | 18 | 18 | 0 | 0 | 14/20 |
| category=Exclusivity | 16 | 8 | 9 | 1 | 0 | 9/16 |
| category=Expiration Date | 15 | 9 | 9 | 0 | 0 | 6/15 |
| category=Governing Law | 24 | 11 | 13 | 3 | 1 | 11/24 |
| category=Insurance | 19 | 11 | 15 | 4 | 0 | 11/19 |
| category=Non-Compete | 13 | 6 | 8 | 2 | 0 | 7/13 |
| category=Renewal Term | 6 | 1 | 2 | 1 | 0 | 6/6 |
| category=Termination For Convenience | 13 | 8 | 7 | 0 | 1 | 7/13 |
| phrasing=colloquial | 93 | 45 | 53 | 8 | 0 | 53/93 |
| phrasing=formal | 95 | 58 | 66 | 10 | 2 | 50/95 |
| similar_clause_elsewhere=True | 7 | 5 | 5 | 1 | 1 | 2/7 |
| sibling_same_category=True | 34 | 21 | 23 | 3 | 1 | 17/34 |
| sibling_conflicting_value=True | 12 | 11 | 11 | 0 | 0 | 6/12 |
| entity_mentioned_in_other_docs=True | 13 | 6 | 6 | 1 | 1 | 5/13 |
| family(same-company doc present)=True | 73 | 40 | 47 | 8 | 1 | 44/73 |
| kag_plan_active=False | 85 | 40 | 40 | 0 | 0 | 0/85 |
| kag_plan_active=True | 103 | 63 | 79 | 18 | 2 | 103/103 |

## KAG-lite activation by query type (K30, ingest 1)

| style | n | active | plan = gold document |
|---|---|---|---|
| company_unnamed_dated | 39 | 3 | 0 |
| exact_filename | 38 | 29 | 26 |
| named_family | 44 | 37 | 20 |
| named_plain | 32 | 29 | 27 |
| title_only | 35 | 5 | 0 |

Inactive reasons: no entity named: 79, 4 documents match; too ambiguous: 1, named entities share no document: 3, list question: 2. Plan modes: unique: 86, none: 83, multi: 17, None: 2.

## Baseline A30 failure decomposition

| outcome | n |
|---|---|
| success | 103 |
| document-level candidate miss | 5 |
| chunk-level candidate miss | 59 |
| ranking miss | 21 |

## Every changed outcome (K30 vs A30, ingest 1)

| question | change | style / format / tier / category | baseline class | plan | plan docs = gold | clause match | gold chunk in A30 pool | mechanism |
|---|---|---|---|---|---|---|---|---|
| ea4-antiassignment-aspirityholdingsllc0-a26ec0 | **GAIN** | named_plain / txt / 1 / Anti-Assignment | chunk-level candidate miss | unique | yes | yes | no | discovery (gold chunk outside the 30-pool) |
| ea4-antiassignment-ideanomicsinc2016033-775e84 | **GAIN** | named_family / txt / 2 / Anti-Assignment | chunk-level candidate miss | multi | no | yes | no | discovery (gold chunk outside the 30-pool) |
| ea4-auditrights-anixabiosciencesinc0-143e8d | **GAIN** | exact_filename / txt / 1 / Audit Rights | chunk-level candidate miss | unique | yes | detected audit_rights | no | discovery (gold chunk outside the 30-pool) |
| ea4-auditrights-bellringbrandsinc020-c105ef | **GAIN** | named_plain / txt / 1 / Audit Rights | chunk-level candidate miss | unique | yes | none | no | discovery (gold chunk outside the 30-pool) |
| ea4-auditrights-glumobileinc20070319-73b5e3 | **GAIN** | named_family / txt / 2 / Audit Rights | chunk-level candidate miss | multi | no | yes | no | discovery (gold chunk outside the 30-pool) |
| ea4-auditrights-goldresourcecorp1211-9396e0 | **GAIN** | exact_filename / txt / 1 / Audit Rights | ranking miss | unique | yes | detected audit_rights | yes | ranking (gold chunk in the pool, outside the top 12) |
| ea4-auditrights-ideanomicsinc2016033-775e84 | **GAIN** | named_family / txt / 2 / Audit Rights | chunk-level candidate miss | multi | no | none | no | discovery (gold chunk outside the 30-pool) |
| ea4-exclusivity-ambassadoreyeweargro-765366 | **GAIN** | named_plain / txt / 1 / Exclusivity | chunk-level candidate miss | unique | yes | none | no | discovery (gold chunk outside the 30-pool) |
| ea4-governinglaw-adurobiotechinc06022-cb61dc | **LOSS** | exact_filename / txt / 2 / Governing Law | success | unique | no | detected governing_law | yes | displacement (a baseline gold chunk left the top 12) |
| ea4-governinglaw-edietscominc20001030-a1dc76 | **GAIN** | named_plain / txt / 1 / Governing Law | chunk-level candidate miss | unique | yes | yes | no | discovery (gold chunk outside the 30-pool) |
| ea4-governinglaw-globaltechnologieslt-d362d9 | **GAIN** | named_plain / txt / 1 / Governing Law | ranking miss | unique | yes | yes | yes | ranking (gold chunk in the pool, outside the top 12) |
| ea4-governinglaw-ideanomicsinc2015112-bfb865 | **GAIN** | named_family / txt / 2 / Governing Law | chunk-level candidate miss | multi | no | yes | no | discovery (gold chunk outside the 30-pool) |
| ea4-insurance-scansourceinc2019082-c83f43 | **GAIN** | named_family / txt / 2 / Insurance | ranking miss | multi | no | yes | yes | ranking (gold chunk in the pool, outside the top 12) |
| ea4-insurance-spienergycoltd030920-579ee4 | **GAIN** | named_family / txt / 2 / Insurance | ranking miss | unique | yes | yes | yes | ranking (gold chunk in the pool, outside the top 12) |
| ea4-insurance-telkomsaltd01302003e-0dfd42 | **GAIN** | named_plain / txt / 1 / Insurance | ranking miss | unique | yes | yes | yes | ranking (gold chunk in the pool, outside the top 12) |
| ea4-insurance-xlitechnologiesinc12-058df4 | **GAIN** | named_family / txt / 2 / Insurance | chunk-level candidate miss | unique | yes | yes | no | discovery (gold chunk outside the 30-pool) |
| ea4-noncompete-legacyeducationallia-b9f432 | **GAIN** | named_family / txt / 2 / Non-Compete | ranking miss | unique | yes | detected non_compete | yes | ranking (gold chunk in the pool, outside the top 12) |
| ea4-noncompete-telkomsaltd01302003e-0dfd42 | **GAIN** | named_plain / txt / 1 / Non-Compete | chunk-level candidate miss | unique | yes | yes | no | discovery (gold chunk outside the 30-pool) |
| ea4-renewalterm-bellringbrandsinc020-c105ef | **GAIN** | exact_filename / txt / 1 / Renewal Term | ranking miss | unique | yes | yes | yes | ranking (gold chunk in the pool, outside the top 12) |
| ea4-terminationforconvenience-separateaccountiiofa-11681c | **LOSS** | company_unnamed_dated / txt / 1 / Termination For Convenience | success | unique | no | detected termination_for_convenience | yes | displacement (a baseline gold chunk left the top 12) |

## Authorization, provenance and variability

- Non-active/non-current chunks returned per arm: base2:A30: 0, base:A30: 0, kag2:A30: 0, kag2:K30: 0, kag:A30: 0, kag:K30: 0
- Graph (kag): 300 documents, 969 entities, 1105 entity edges {'span': 920, 'none': 185}, 12083 clause edges, 0 orphans; violations {'edge_chunk_missing': 0, 'edge_chunk_other_version': 0, 'span_out_of_range': 0, 'span_slice_empty': 0, 'clause_chunk_missing': 0, 'clause_chunk_other_version': 0}
- Graph (kag2): 300 documents, 969 entities, 1105 entity edges {'span': 920, 'none': 185}, 12083 clause edges, 0 orphans; violations {'edge_chunk_missing': 0, 'edge_chunk_other_version': 0, 'span_out_of_range': 0, 'span_slice_empty': 0, 'clause_chunk_missing': 0, 'clause_chunk_other_version': 0}
- Final-12 same chunk-text set, baseline ingest 2 vs 1: 163/188
- Final-12 same chunk-text set, baseline on KAG index vs base 1: 163/188
- Version correctness: not applicable (one version per document); revocation and supersession were not exercised.

## Latency and indexing cost

| step | p50 | p95 | mean |
|---|---|---|---|
| A30 production call | 0.053s | 0.061s | 0.054s |
| K30 total | 0.097s | 0.109s | 0.081s |
| KAG extra | 0.045s | 0.055s | 0.027s |

| ingest | wall s | CPU s | embed GPU s | SQLite MB | data dir MB | peak RSS parent / child MB | chunks |
|---|---|---|---|---|---|---|---|
| base | 1416 | 8147 | 221 | 63.7 | 166.8 | 1914 / 5682 | 7854 |
| base2 | 1432 | 8278 | 217 | 63.7 | 166.8 | 1918 / 5921 | 7854 |
| kag | 1394 | 8097 | 218 | 68.7 | 171.8 | 1914 / 5872 | 7854 |
| kag2 | 1365 | 8028 | 217 | 68.8 | 171.9 | 1921 / 5939 | 7854 |

KAG overhead vs mean of baseline ingests: wall -3.1%, SQLite +8.0%, RSS +1.4%. Baseline ingest-to-ingest wall spread 1.1%. Cumulative GPU (Ollama embedding) 902 s of 3600 s.

## Limits that always apply

Retrieval of CUAD-annotated evidence is not answer accuracy; no generation, no human correctness labels, no real-document test. A significant aggregate result must not hide a subgroup regression (criterion C6) and would not by itself justify any production change.
