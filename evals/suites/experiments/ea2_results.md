# E-A2 results: CUAD-200 retrieval, KAG-lite and candidate depth (2026-11-19)

Branch `e-a1-retrieval-ladder` (E-A1 commits preserved). Retrieval only; no production code, schema, protocol or daemon change. Pre-registration `ea2_preregistration.md` was committed before any run. Full tables: `ea2_results_full.md`. **Nothing here enables KAG-lite or approves any candidate.**

## Verdict

KAG-lite shows a **large, one-directional, but not statistically conclusive** retrieval gain on its home domain (named-contract clause questions) at 200 documents: 5 questions gained, 0 lost, exact p = 0.0625. It cannot reach p < 0.05 with 5 discordant pairs and 23 questions (the pre-registered requirement was 6 gained, 0 lost), so the result is **inconclusive on significance, positive on the practical threshold (net +5 >= 3)**. It does nothing for cross-document questions as built (the plan never fires). Deeper candidate pools raise pool recall but do not raise (and slightly lower) final-12 recall without a better ranker. Recommendation in the last section.

## Corpus verification

`~/docket-scale/libs/lib200`: 200 files = 12 CUAD PDFs + 188 `.txt` contracts; no duplicate SHA-256; the 12 PDFs are byte-identical to the repository copies; all 188 text files are byte-identical to `~/docket-scale/cuad_v1/full_contract_txt`. The library was copied to `~/docket-ea2/corpus/lib200` (tree hash identical) and every index was built from the copy. Evaluation split: the 23 answerable questions of `gold-cuad-scale.yaml`, never retrieved in E-A1 (it was the held-out role there); `gold-cuad.yaml`'s questions were excluded as already seen. Two corrections found during verification: (1) 6 of 51 gold spans also occur verbatim in distractor files, so relevance was made **document-aware** (the chunk must also come from the gold contract); (2) the five library-wide `cuad-x-govlaw-*` questions have invalid gold at 200 documents and were excluded. 9 mechanically **composed** cross-document questions (two same-clause questions over two contracts; not human-reviewed) were added as an exploratory set because no valid cross-document CUAD questions exist. All gold spans were confirmed present in a chunk of their gold document after ingestion (0 unreachable).

## Results (document-aware; final context 12; all-spans@12 is the primary endpoint)

Primary set, n = 23 clause-lookup questions:

| Arm | all@12 | recall@5 | recall@10 | MRR | nDCG@10 | source precision@12 | top-1 in gold contract |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A30 baseline (pool 30) | 16/23 (69.6%) | 0.478 | 0.609 | 0.220 | 0.306 | 0.862 | 1.000 |
| K30 KAG-lite | 21/23 (91.3%) | 0.739 | 0.913 | 0.454 | 0.563 | 0.899 | 1.000 |
| A60 (pool 60) | 14/23 (60.9%) | 0.478 | 0.565 | 0.216 | 0.296 | 0.884 | 1.000 |
| K60 | 21/23 (91.3%) | 0.739 | 0.913 | 0.438 | 0.549 | 0.913 | 1.000 |

Paired tests on all-spans@12 (exact two-sided McNemar):

| Comparison | n | gained | lost | raw p | Holm p | delta, 95% CI | CI of gain share |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **PRIMARY (pre-specified): K30 vs A30** | 23 | 5 | 0 | **0.0625** | not adjusted | +0.217 [+0.043, +0.391] | [0.48, 1.00] |
| A60 vs A30 (exploratory) | 23 | 0 | 2 | 0.50 | 1.00 | -0.087 [-0.217, 0.000] | [0.00, 0.84] |
| K60 vs K30 (exploratory) | 23 | 0 | 0 | 1.00 | 1.00 | 0 | n/a |
| K60 vs A60 (exploratory) | 23 | 7 | 0 | 0.0156 | 0.078 | +0.304 [+0.130, +0.522] | [0.59, 1.00] |
| K30 vs A30, composed cross-doc (exploratory) | 9 | 0 | 0 | 1.00 | 1.00 | 0 | n/a |
| K30 vs A30, primary + composed (exploratory) | 32 | 5 | 0 | 0.0625 | 0.25 | +0.156 [+0.031, +0.281] | [0.48, 1.00] |
| control: baseline retrieval on the KAG-built index | 23 | 0 | 0 | 1.00 | n/a | 0 | n/a |

The primary result meets the practical threshold (net >= 3) but not significance; the interval on the pass-rate difference excludes zero only because its bootstrap treats 23 questions as independent, while the exact test cannot reject. **Treat it as promising and unconfirmed, not as proof.** The K60-vs-A60 p = 0.0156 does not survive Holm (0.078) and mostly reflects pool 60 hurting the baseline.

Gained by KAG (all 5 also gained at K60): `cuad-govlaw-bloomenergycorp`, `cuad-govlaw-pfhospitalitygroupinc`, `cuad-effdate-westpharmaceuticalservicesinc`, `cuad-tfc-netgearinc`, `cuad-auditrights-westpharmaceuticalservicesinc`. Lost: none. By clause category: govlaw +2, tfc +1, effdate +1, auditrights +1, no change in the other eight categories (n of 1 to 3 per category; nothing can be concluded per category).

## Failure decomposition: candidate generation vs final ranking

Gold evidence is **never lost at document level** on the primary set: every gold contract is in the pool (0 document-level misses) and the baseline's top-1 chunk is always from the right contract. Failures are within the right contract.

| Outcome | Primary A30 | Primary A60 | Composed A30 | Composed A60 |
| --- | --- | --- | --- | --- |
| all spans in final 12 | 16 | 14 | 1 | 4 |
| ranking miss (all spans in pool, not in final 12) | 3 | 7 | 4 | 4 |
| document-level candidate miss | 0 | 0 | 0 | 0 |
| chunk-level candidate miss (right document, gold chunk not in pool) | 4 | 2 | 4 | 1 |

| Pool depth | primary all-spans in pool | composed all-spans in pool |
| --- | --- | --- |
| 30 | 0.826 | 0.556 |
| 60 | 0.913 | 0.889 |

- Doubling candidate depth raises pool recall (especially cross-document: 0.56 to 0.89) but **lowers** final-12 recall on the primary set (16 to 14): ranking misses rise from 3 to 7 because the 12-slot cut now has more competitors. Candidate depth and ranking must be changed together; E-A1 showed the available rerankers do not fix ranking.
- KAG fixed 3 chunk-level candidate misses and 2 ranking misses: it works by running a clause-focused search inside the named contract and fusing it in, which supplies the missing chunk.
- Composed cross-document: A30 passes 1/9 and A60 4/9 (post-hoc, not pre-registered: +3 / 0, raw p = 0.25). **KAG-lite never activated on these 9 questions** (reason: "named entities share no document": the planner intersects entities and a two-contract question has none), so it cannot help them as built.

## KAG-lite behaviour, cost and integrity

- Plan active on 23/23 primary questions (they name the contract and company); the narrowed set contained every gold contract on 23/23 and exactly the gold set on 21/23 (2 broadened). All five gains occurred on active plans; there were no inactive-plan changes on the primary set.
- Authorization: 0 chunks from non-active or non-current versions in any arm (6 arms, all questions). Provenance of the graph (200 documents, 682 entities, 720 entity edges: 622 with span evidence, 98 without; 8,987 clause edges; 0 orphan entities): 0 edges pointing at missing chunks, 0 at another version's chunk, 0 out-of-range spans, 0 empty spans. Revocation and supersession could not be exercised (one version per document).
- Baseline additivity: with the graph built, baseline retrieval returns the same final-12 set as on the baseline index for 27/32 questions (same order 18/32) and identical all-spans@12 outcomes. A second independent baseline ingest differs from the first on the same scale (same set 30/32, order 24/32), so this variation is ingest/embedding nondeterminism and is not attributable to the graph; the experiment cannot separate a small graph effect from that noise.
- Query latency (warm embedding model, 32 questions): baseline p50 0.044 s, p95 0.055 s; KAG adds 0.040 s p50 (0.047 s p95), total 0.084 s p50. Pool 60: 0.047 s.
- Indexing overhead (single run each): wall 630 s baseline, 664 s repeat baseline, 675 s with KAG (+7% vs the first baseline, within the 5% spread between the two baseline ingests); CPU 6,026 vs 6,359 CPU-seconds; SQLite 47.6 vs 51.2 MB (+3.6 MB); embedding GPU time unchanged (154 s). Peak RSS: parent about 1.5 GB, largest parse child 5.4 GB (baseline) and 6.1 GB (KAG run); query phase 860 MB. Ingest is dominated by CPU Docling parsing of the 12 PDFs; no reranker or second model was loaded.
- GPU: 472 s of the 3,600 s E-A2 allowance (Ollama embedding only; VRAM about 3.5 GiB with the embedding model resident; no generation model loaded).

## Limitations

- n = 23 primary questions, all clause lookups that **name the contract and company**, which is exactly what KAG-lite's entity matching needs; real users may not phrase questions that way. This is KAG-lite on its home domain, not a general result.
- The 12 gold contracts and clause topics are the same as the E-A1 dev CUAD set where KAG also gained 4 / lost 0: this is a scale replication with new questions, not independent documents. Gains of 4 and 5 on overlapping contracts are not two independent confirmations.
- Gold contracts are PDFs parsed by Docling; the 188 distractors are plain text. Format difference is a confound for chunk shape and source precision.
- Composed questions are mechanical, unreviewed and few (9); the cross-document findings are descriptive.
- Single ingest per index; ingest-to-ingest variation exists. Retrieval ignores named-file scope signals and follow-up rewriting (production skips KAG when a file is named explicitly).
- Questions share contracts, so the effective sample is smaller than 23; bootstrap intervals are optimistic.
- Retrieval metrics only; no answer correctness, no human labels.

## Recommendation

**Continue KAG-lite development as a contract-scoped feature, still disabled by default; do not enable it on this evidence.** Next steps in priority order:

1. **Independent confirmation of KAG-lite** on a different contract set (new documents, at least 40 clause questions, planned for at least 6 discordant gains if the true effect is as measured), with the pre-registered rule copied forward. Include questions that do not name the company, to measure how often the plan fires on realistic phrasing.
2. **Multi-entity / cross-document planning**: replace the intersection with per-entity document sets (fan out one scoped clause search per named contract, then fuse). Composed questions fail at both pool and ranking stages, and the planner currently never fires on them. This is deterministic and fits the existing provenance model.
3. **Chunk-level clause retrieval inside the right document** is the bigger lever than candidate depth: 0 of 23 primary questions lost the right document, 7 of 23 lost the right chunk (4 candidate-generation misses, 3 ranking misses). Do not increase pool depth to 60 alone.
4. **Human labels** (pilot packet below) before any correctness claim.
5. Do not prioritise rerankers (E-A1) or a deeper pool on these results.

## Human-label pilot packet (prepared, not completed)

Location (outside Git, private): `~/docket-ea2/human-pilot/`: `reviewer_packet.md` (rules, field definitions, 20 cases with question, system answer and the full cited passages), `pilot_sheet.csv` and `pilot_sheet.jsonl` (all ten judgment fields from `ea1_human_label_protocol.md` empty), and `pilot_selection_key.json` (**do not give to the reviewer**: why each case was chosen and its original stratum). Generated by `ea2_pilot_packet.py` from the existing 80-item sheet; it refuses to run if the sheet already carries labels. Composition: 4 easy lookups, 4 difficult multi-step or apparent wrongful declines, 4 unanswerable, 3 conflicting-evidence (current value after approvals or amendments), 5 citation-sensitive long answers; presented in a shuffled order that does not reveal category; 4 of the 20 are the sheet's seeded-error attention checks. **No judgment field was filled. The pilot is not human validation until a reviewer returns labels.** Item ids match the 80-item sheet so returned labels merge back. Estimated reviewer time 40 to 60 minutes; the second-reviewer and 30-row kappa plan in the protocol still applies.

## Reproduce

```sh
cd <repo>/evals/suites/experiments
export DOCKET_DATA_DIR=$HOME/docket-ea2/tmp-home      # scripts refuse anything outside $HOME/docket-ea2
PY=<backend venv>/bin/python; export PYTHONPATH=<repo>/backend/src
cp -r ~/docket-scale/libs/lib200 ~/docket-ea2/corpus/   # scratch copy, tree hash checked
$PY ea2_collect.py ingest --index base ; $PY ea2_collect.py ingest --index kag
$PY ea2_collect.py query --out ~/docket-ea2/out/collect.json
$PY ea2_collect.py ingest --index base2 ; $PY ea2_collect.py repeat --out ~/docket-ea2/out/repeat-base2.json   # ingest-noise control
$PY ea2_report.py --collect ~/docket-ea2/out/collect.json --md ea2_results_full.md
$PY ea2_pilot_packet.py --labels-dir ~/docket-eval-results-2026-11-10/labels --out ~/docket-ea2/human-pilot
```
Settings: `qwen3-embedding:0.6b`, RRF, pool 30 or 60 per leg, final 12, `DOCKET_KAG_SCOPING=on` at ingest of the KAG index only, production `QueryService._kag_scope` unmodified. Raw candidates (`collect.json`) and indexes stay in `~/docket-ea2`, outside Git.

## Cleanup state

Only `~/docket-ea2` was written (indexes about 0.4 GB, corpus copy 13 MB, outputs). The original `lib200`, `~/docket-scale`, user data and both Codex worktrees were not modified. The E-A1 model cache (`~/docket-ea1/hf`) was not used or extended; no model was downloaded. Remove scratch with `rm -rf ~/docket-ea2/data` when no longer needed.
