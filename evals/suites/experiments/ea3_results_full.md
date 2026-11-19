# E-A3 results: independent CUAD confirmation (72 questions, 39 contracts, 200-document library)

Manifest built from git 8830104; library tree sha256 ae142af51b84bc51...; label provenance: CUAD v1 expert annotations (The Atticus Project, CC BY 4.0, master_clauses.csv) mechanically converted to questions and short verbatim spans; NOT reviewed by a Docket human; not human-validated by this project.

## Pre-registered decision

| criterion | met | observed |
|---|---|---|
| net gain >= 5 and gains > losses | yes | gained 5, lost 0, net +5 |
| exact two-sided McNemar p < 0.05 | **no** | p = 0.0625 |
| regression tolerance: lost <= 3 and lost <= 1/3 of gains | yes | lost 0 |
| replicate ingest pair net >= 3 in the same direction | yes | gained 5, lost 0, net +5, p = 0.0625 |
| zero authorization violations (all arms) | yes | 0 |
| zero graph provenance violations (both KAG ingests) | yes | {'kag': 0, 'kag2': 0} |
| KAG extra latency p50 <= 0.1s and p95 <= 0.25s | yes | p50 0.034s, p95 0.043s |
| ingest wall overhead <= 15% vs the mean of two baseline ingests | yes | +2.7% (283s vs 276s) |
| SQLite growth <= 15% | yes | +7.4% |
| peak RSS growth <= 20% | yes | -0.3% |

**Verdict: INCONCLUSIVE (practical gain but significance or replication not met)**

Primary: all-spans@12 K30 vs A30 on 72 questions: delta +0.069, paired-bootstrap 95% CI [+0.014, +0.139], gain-share Clopper-Pearson CI [0.48, 1.00]. With n = 72, p < 0.05 needs gained:lost of at least 6:0, 8:1 or 10:2. Non-significance would not show equivalence.

## Arm metrics (means over all questions; pool_* = fused top-30 candidate recall of the baseline)

| arm | recall@5 | recall@10 | recall@12 | all@12 | mrr | ndcg@10 | src_precision@12 | top1_gold_doc | pool_all | pool_recall |
|---|---|---|---|---|---|---|---|---|---|---|
| A30 baseline (ingest 1) (all@12 51/72, Wilson [0.59, 0.80]) | 0.542 | 0.681 | 0.708 | 0.708 | 0.348 | 0.425 | 0.502 | 0.750 | 0.833 | 0.833 |
| K30 KAG-lite (ingest 1) (all@12 56/72, Wilson [0.67, 0.86]) | 0.542 | 0.736 | 0.778 | 0.778 | 0.373 | 0.456 | 0.523 | 0.764 | 0.833 | 0.833 |
| A30 baseline (ingest 2) (all@12 51/72, Wilson [0.59, 0.80]) | 0.542 | 0.681 | 0.708 | 0.708 | 0.347 | 0.425 | 0.500 | 0.750 | 0.833 | 0.833 |
| K30 KAG-lite (ingest 2) (all@12 56/72, Wilson [0.67, 0.86]) | 0.542 | 0.736 | 0.778 | 0.778 | 0.374 | 0.457 | 0.524 | 0.764 | 0.833 | 0.833 |

## Paired comparisons (all-spans@12)

| comparison | gained | lost | net | raw p | CI(delta) | CI(gain share) |
|---|---|---|---|---|---|---|
| **PRIMARY K30 vs A30 (ingest 1)** | 5 | 0 | +5 | 0.0625 | +0.069 [+0.014, +0.139] | [0.48, 1.00] |
| replicate K30 vs A30 (ingest 2) | 5 | 0 | +5 | 0.0625 | +0.069 [+0.014, +0.139] | [0.48, 1.00] |
| control: A30 on KAG index 1 vs base index 1 | 0 | 0 | +0 | 1.0000 | +0.000 [+0.000, +0.000] | n/a |
| control: base ingest 2 vs base ingest 1 | 0 | 0 | +0 | 1.0000 | +0.000 [+0.000, +0.000] | n/a |
| cross: K30 (ingest 1) vs A30 (ingest 2) | 5 | 0 | +5 | 0.0625 | +0.069 [+0.014, +0.139] | [0.48, 1.00] |
| cross: K30 (ingest 2) vs A30 (ingest 1) | 5 | 0 | +5 | 0.0625 | +0.069 [+0.014, +0.139] | [0.48, 1.00] |

## Subgroups, K30 vs A30, ingest 1 (descriptive only; cells are small)

| group | n | A30 pass | K30 pass | gained | lost | KAG plan active |
|---|---|---|---|---|---|---|
| style: file | 25 | 22 | 24 | 2 | 0 | 21/25 |
| style: named | 25 | 16 | 19 | 3 | 0 | 18/25 |
| style: title | 22 | 13 | 13 | 0 | 0 | 4/22 |
| phrasing: colloquial | 35 | 26 | 29 | 3 | 0 | 23/35 |
| phrasing: formal | 37 | 25 | 27 | 2 | 0 | 20/37 |
| category: Agreement Date | 3 | 3 | 3 | 0 | 0 | 3/3 |
| category: Anti-Assignment | 8 | 7 | 7 | 0 | 0 | 5/8 |
| category: Audit Rights | 8 | 7 | 7 | 0 | 0 | 4/8 |
| category: Cap On Liability | 1 | 0 | 0 | 0 | 0 | 0/1 |
| category: Effective Date | 3 | 3 | 3 | 0 | 0 | 3/3 |
| category: Exclusivity | 8 | 4 | 4 | 0 | 0 | 2/8 |
| category: Expiration Date | 5 | 3 | 3 | 0 | 0 | 3/5 |
| category: Governing Law | 8 | 4 | 6 | 2 | 0 | 5/8 |
| category: Insurance | 8 | 7 | 8 | 1 | 0 | 7/8 |
| category: Non-Compete | 8 | 4 | 6 | 2 | 0 | 6/8 |
| category: Renewal Term | 4 | 2 | 2 | 0 | 0 | 1/4 |
| category: Termination For Convenience | 8 | 7 | 7 | 0 | 0 | 4/8 |
| type: numeric | 24 | 18 | 18 | 0 | 0 | 14/24 |
| type: single_fact | 48 | 33 | 38 | 5 | 0 | 29/48 |
| same-company distractor present | 2 | 1 | 1 | 0 | 0 | 1/2 |

## KAG-lite activation and targeting (K30, ingest 1)

- Active on 43/72; plan document set contains the gold contract on 38/43 and equals it on 38.
- Inactive reasons: no entity named: 29
- Activation by handle style (company name present only in `named` questions and, via the file name, `file` questions): named: 18/25, file: 21/25, title: 4/22
- Plan modes: unique: 43, none: 29; clause detected on 46 questions.

## Failure analysis of every changed outcome (K30 vs A30, ingest 1)

| question | change | style / phrasing / category | A30 failure class | KAG plan | KAG docs = gold doc | clause match | gold chunk in A30 pool | mechanism |
|---|---|---|---|---|---|---|---|---|
| ea3-governinglaw-cheetahmobileinc04222014 | **GAIN** | named / colloquial / Governing Law | chunk-level candidate miss | unique | yes | no clause detected | no | discovery (gold chunk was outside the 30-pool; KAG's scoped search supplied it) |
| ea3-governinglaw-cherryhillmortgageinvest | **GAIN** | named / formal / Governing Law | ranking miss | unique | yes | yes (governing_law) | yes | ranking (gold chunk was in the pool but outside the top 12; KAG's scoped candidates moved it in) |
| ea3-insurance-gooseheadinsuranceinc040 | **GAIN** | file / colloquial / Insurance | ranking miss | unique | yes | yes (insurance) | yes | ranking (gold chunk was in the pool but outside the top 12; KAG's scoped candidates moved it in) |
| ea3-noncompete-hospitalityinvestorstrus | **GAIN** | named / formal / Non-Compete | chunk-level candidate miss | unique | yes | yes (non_compete) | no | discovery (gold chunk was outside the 30-pool; KAG's scoped search supplied it) |
| ea3-noncompete-immunomedicsinc08072019e | **GAIN** | file / colloquial / Non-Compete | ranking miss | unique | yes | yes (non_compete) | yes | ranking (gold chunk was in the pool but outside the top 12; KAG's scoped candidates moved it in) |

Mechanism counts: GAIN discovery: 2, GAIN ranking: 3. Right document retrieved in the baseline for every question where `top1_gold_doc` is 1: 54/72; document-level candidate misses in the baseline pool: 2.

## Baseline A30 failure decomposition (all questions)

| outcome | n |
|---|---|
| success | 51 |
| chunk-level candidate miss | 10 |
| ranking miss | 9 |
| document-level candidate miss | 2 |

## Authorization, provenance and index-variability checks

- Non-active/non-current chunks returned, per arm: base2:A30: 0, base:A30: 0, kag2:A30: 0, kag2:K30: 0, kag:A30: 0, kag:K30: 0
- Graph (kag): 200 documents, 726 entities, 758 entity edges {'span': 631, 'none': 127}, 8388 clause edges, 0 orphans; violations {'edge_chunk_missing': 0, 'edge_chunk_other_version': 0, 'span_out_of_range': 0, 'span_slice_empty': 0, 'clause_chunk_missing': 0, 'clause_chunk_other_version': 0}
- Graph (kag2): 200 documents, 726 entities, 758 entity edges {'span': 631, 'none': 127}, 8388 clause edges, 0 orphans; violations {'edge_chunk_missing': 0, 'edge_chunk_other_version': 0, 'span_out_of_range': 0, 'span_slice_empty': 0, 'clause_chunk_missing': 0, 'clause_chunk_other_version': 0}
- Final-12 equality by chunk text, baseline ingest 2 vs 1: same set 64/72, same order 46/72
- Final-12 equality by chunk text, baseline on KAG index 1 vs base 1: same set 64/72, same order 45/72
- Final-12 equality by chunk text, baseline on KAG index 2 vs base 1: same set 64/72, same order 49/72
- Version correctness not applicable (one version per document). Revocation/supersession not exercised.

## Latency (warm embedding model, per question)

| step | p50 | p95 | mean |
|---|---|---|---|
| A30 production call (base index) | 0.038s | 0.043s | 0.038s |
| A30 production call (base index 2) | 0.040s | 0.046s | 0.039s |
| K30 total (production call + KAG scoping, KAG index 1) | 0.072s | 0.080s | 0.061s |
| KAG extra only (index 1) | 0.034s | 0.043s | 0.023s |
| KAG extra only (index 2) | 0.033s | 0.041s | 0.022s |

## Indexing cost (four independent ingests of the same 200 files)

| ingest | wall s | CPU s | embed GPU s | SQLite MB | data dir MB | peak RSS parent / child MB | chunks |
|---|---|---|---|---|---|---|---|
| base | 279 | 162 | 145 | 47.0 | 109.8 | 1569 / 1569 | 4691 |
| base2 | 273 | 159 | 141 | 47.1 | 109.7 | 1596 / 1406 | 4691 |
| kag | 288 | 173 | 144 | 50.5 | 113.2 | 1579 / 1386 | 4691 |
| kag2 | 279 | 164 | 141 | 50.5 | 113.1 | 1579 / 1579 | 4691 |

KAG overhead vs mean of the two baseline ingests: wall +2.7%, SQLite +7.4%. Spread between the two baseline ingests: wall 2.2%.

Query phase: peak RSS 1002 MB; VRAM peak 3.52 GiB (embedding model only). Cumulative additional GPU time (Ollama embedding): 583 s of 3600 s.
