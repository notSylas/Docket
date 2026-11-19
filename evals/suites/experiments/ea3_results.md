# E-A3 results: independent confirmation of KAG-lite (2026-11-19)

Branch `e-a1-retrieval-ladder` (E-A1/E-A2 commits preserved). Retrieval only; no production, schema, protocol, UI or daemon change; KAG-lite untouched and disabled by default. Pre-registration `ea3_preregistration.md` and the manifest were committed before any retrieval query; the report script ran unmodified (no amendments). Full tables: `ea3_results_full.md`.

## Verdict (mechanical, per the pre-registered rules): INCONCLUSIVE

KAG-lite again gained 5 and lost 0 on contracts it had never seen, but the exact paired test cannot reach significance with 5 discordant pairs (p = 0.0625), so the pre-registered significance criterion failed. Every safety, regression and cost criterion passed. **Recommendation: do not enable; the effect is consistent but still unconfirmed because the study was underpowered.**

| Criterion | Met | Observed |
| --- | --- | --- |
| net >= +5 and gains > losses | yes | gained 5, lost 0 |
| exact two-sided McNemar p < 0.05 | **no** | p = 0.0625 |
| losses <= 3 and <= 1/3 of gains | yes | 0 |
| replicate ingest pair net >= +3 | yes | 5 gained, 0 lost (same questions; see caveat) |
| 0 authorization violations | yes | 0 across 6 arms |
| 0 graph-provenance violations | yes | 0 in both KAG ingests |
| KAG extra latency p50 <= 0.10 s, p95 <= 0.25 s | yes | 0.034 s, 0.043 s |
| ingest wall overhead <= 15% | yes | +2.7% (baseline spread 2.2%) |
| SQLite growth <= 15% | yes | +7.4% |
| peak RSS growth <= 20% | yes | -0.3% |

## Benchmark (independent, manifest `ea3_manifest.json`)

200 CUAD contracts (`.txt`), selected with a fixed seed from contracts whose files and companies appear in neither E-A1 nor E-A2 (271 of 510 eligible); 70 targets plus 130 distractors; library tree sha256 `ae142af5...`. 72 answerable questions over 39 contracts and 12 clause categories, three document handles (company named 25; unique title with no company 22; exact file name 25) and two phrasings (CUAD wording 37; colloquial, ambiguous terminology 35). Every gold span is verbatim in one chunk of its gold contract and in no other contract (0 duplicated spans; this drops 49 boilerplate-heavy date candidates, a stated bias toward distinctive clauses); every handle identifies exactly one document. **Labels are CUAD expert annotations converted mechanically; no Docket human reviewed them.** That is independent of the development data but is not human-validated by this project, and the question templates share the E-A1/E-A2 builder.

## Results (all-required-spans Recall@12, document-aware)

| Arm | all@12 | Wilson 95% | recall@5 | recall@10 | MRR | nDCG@10 | source precision@12 | top-1 gold doc |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| A30 baseline | 51/72 (70.8%) | [0.59, 0.80] | 0.542 | 0.681 | 0.348 | 0.425 | 0.502 | 0.750 |
| K30 KAG-lite | 56/72 (77.8%) | [0.67, 0.86] | 0.542 | 0.736 | 0.373 | 0.456 | 0.523 | 0.764 |

Primary pair: 5 gained, 0 lost, 67 unchanged; delta +0.069, paired-bootstrap 95% CI [+0.014, +0.139]; gain-share Clopper-Pearson CI [0.48, 1.00]; exact p = 0.0625. The replicate pair (independent second ingests) and both cross pairs gave the same 5/0. Controls: baseline on the KAG-built index and baseline ingest 2 changed no question outcome. The interval on the difference excludes zero only because the bootstrap treats 72 questions as independent; the exact test is the pre-registered one. A non-significant result is not evidence of equivalence.

**Caveat on the replicate:** the replicate used the same 72 questions on independent ingests, so it shows the outcome is stable under ingest variability (final-12 sets differ on 8 of 72 questions between ingests, pass/fail never did), not that the effect replicates on new questions.

## Why it is inconclusive (power)

With 72 questions a result needs at least 6:0, 8:1 or 10:2 to reach p < 0.05. The observed gain rate is about 7% of questions. A simulation at that rate (post-hoc planning calculation, not a result) gives power of about 38% at n = 72 if KAG never loses a question, 86% at n = 120, 95% at n = 150 and 99% at n = 200; if KAG loses 1% of questions, 25%, 57%, 72% and 85%. The pre-registration stated the 6:0 requirement but did not choose n from a power calculation; **72 questions could not be expected to confirm an effect of this size even if real.**

## Failure analysis (every changed outcome, plus context)

All 5 changed outcomes were gains, all on questions where the plan was active, the plan's document set equalled the gold contract, and the matching entity was found. Mechanism: 2 discovery (gold chunk outside the baseline 30-pool; the scoped clause search supplied it), 3 ranking (gold chunk in the pool but outside the top 12; scoped candidates moved it in). The clause type was detected and tagged the gold chunk in 4 of 5 (the fifth, a governing-law question phrased colloquially, was a discovery gain with no clause detected: the entity scoping alone found it). Source/version selection stayed correct (source precision rose 0.502 to 0.523; version correctness not applicable, one version per document). The five gains: `governinglaw-cheetahmobile` (named, colloquial), `governinglaw-cherryhillmortgage` (named, formal), `insurance-goosehead` (file, colloquial), `noncompete-hospitalityinvestors` (named, formal), `noncompete-immunomedics` (file, colloquial).

What limits KAG-lite (post-hoc descriptive analysis of the 21 baseline failures; baseline failures: 10 chunk-level candidate misses, 9 ranking misses, 2 document-level misses):

| Baseline failures by style | n | KAG plan active | fixed by KAG |
| --- | --- | --- | --- |
| file name (company in file name) | 3 | 2 | 2 |
| named (company in text) | 9 | 6 | 3 |
| title only (no company name) | 9 | 0 | 0 |

- **Missing company names reduce activation, decisively:** the plan fired on 21/25 `file`, 18/25 `named` and only 4/22 `title` questions (reason in all 29 inactive cases: "no entity named"). KAG-lite never helped a question without a company name (0 gains in 22, vs 5 in 50 that had one).
- **Entity coverage gaps even when a company is named:** 7 of 25 named questions did not activate. The questions name a party taken from CUAD's party annotation ("Endorsement Agreement with TOM WATSON", "Franchise Agreement with BURGER KING CORPORATION"), while the graph holds the filing company or a different party extracted from the preamble. That is a graph-extraction coverage issue, not a retrieval one; nothing was changed.
- 5 of the 43 active plans narrowed to a document set that does not contain the gold contract (a named counterparty matched another contract); none of them lost a question, but this is the mechanism by which a soft-scoped plan could hurt, and 0 losses in 43 activations is a small sample.
- 3 questions with an active, correct plan still failed (clause not tagged or gold chunk not ranked), and 2 baseline failures were document-level misses.
- KAG touched at most 5 of 21 baseline failures; 16 remain, 9 of them title-only questions where KAG cannot act.

## Cost and integrity

- Latency (warm model): baseline p50 0.038 s, p95 0.043 s; KAG adds 0.034 s p50 / 0.043 s p95 (0.072 s total p50).
- Indexing (four independent ingests of the same 200 files, txt only, embedding bound): baseline 279 s and 273 s, KAG 288 s and 279 s; CPU 162/159 vs 173/164 s; SQLite 47.0 vs 50.5 MB; embedding GPU time unchanged (about 143 s); peak RSS about 1.5 GB in all. Graph: 726 entities, 758 entity edges (631 with span evidence, 127 without), 8,388 clause edges, 0 orphans, **0 provenance violations in both ingests**; **0 authorization violations in all arms.**
- Baseline variability between two ingests of identical files: same final-12 set on 64/72 questions, same order on 46/72, with identical pass/fail outcomes on every question.
- GPU: 583 s of the 3,600 s allowance (Ollama embedding only; no generation, no reranker, no downloads). Peak VRAM 3.5 GiB (embedding model).

## Limitations

- 72 questions, 39 contracts, one corpus family (CUAD). Only 2 questions had a same-company distractor, so same-company confusion was barely tested.
- Plain-text contracts, not PDFs: the Docling/PDF path was not exercised (E-A2 only).
- Labels are mechanically derived from expert annotations and biased toward spans unique to one contract; boilerplate clauses (a real-world difficulty, especially for date and governing-law clauses) are underrepresented.
- Question templates share the slice builder with E-A1/E-A2, and KAG-lite was developed on CUAD preambles and clause patterns: this is different documents, not a different domain.
- Retrieval only. No answer correctness, no human labels. Named-file scope signals and follow-ups are ignored (production skips KAG when a file is named explicitly).
- Combined with E-A2 the picture is consistent: E-A1 dev 4 gained / 0 lost (overlapping contracts), E-A2 5/0 on 23 questions, E-A3 5/0 on 72 questions on different contracts. Pooling E-A2 and E-A3 (10 gained, 0 lost) would give a descriptive exact p of about 0.002, but **that pooling is post hoc, was not pre-registered, and E-A3 was designed after E-A2 showed the effect, so it is not used for the verdict.**

## Recommendation

1. **Production enablement: no.** The pre-registered confirmation is inconclusive, nothing has been validated on PDFs at scale, on real documents or end to end, and there are no human labels.
2. **Further research on KAG-lite: yes, it earns it.** Three experiments, zero losses in 14 gained questions, no authorization or provenance violation, negligible latency and indexing cost. A properly powered confirmation (at least 150 new questions from the remaining unused CUAD contracts, powered at about 95% for a 7% gain rate with no losses, same pre-registered rules) would settle significance cheaply (about 15 minutes of compute). Include PDFs for a subset and questions with same-company documents.
3. **Where the larger headroom is:** 16 of 21 baseline failures were untouched, 9 of them questions with no company name. A planner or graph change (clause-driven scoping without an entity, better party coverage including counterparties) is a different feature from what E-A3 tested; it was explicitly out of scope and is not recommended on this evidence, only identified as the biggest gap. Cross-document per-entity fan-out remains a separate, untested proposal.
4. **Improve baseline candidate generation in parallel:** the baseline loses 10 questions to chunk-level candidate misses and 9 to ranking inside the right document, independent of KAG.
5. Human labels (0 of 20 pilot, 0 of 80) remain the gate for any correctness claim; see `ea3_human_handoff.md`.

## Reproduce

```sh
cd <repo>/evals/suites/experiments
export DOCKET_DATA_DIR=$HOME/docket-ea3/tmp-home PYTHONPATH=<repo>/backend/src
PY=<backend venv>/bin/python
# CUAD_v1.zip -> ~/docket-ea3/raw (zipfile extraction of master_clauses.csv and full_contract_txt/ only)
$PY ea3_build.py prepare ; $PY ea3_collect.py ingest --index base ; $PY ea3_build.py gold     # manifest (already committed)
for ix in kag base2 kag2; do $PY ea3_collect.py ingest --index $ix; done
$PY ea3_collect.py query --out ~/docket-ea3/out/collect.json
$PY ea3_report.py --collect ~/docket-ea3/out/collect.json --md ea3_results_full.md
```
Frozen settings: `qwen3-embedding:0.6b`, RRF, pool 30 per leg, final 12, `DOCKET_KAG_SCOPING=on` at ingest of `kag` and `kag2` only. Raw candidates (`collect.json`) and indexes stay in `~/docket-ea3` outside Git.

## Cleanup state

Only `~/docket-ea3` was written (indexes about 0.45 GB, raw CUAD extraction, outputs). The original CUAD zip, `~/docket-scale`, `~/docket-ea2` (including the unchanged 20-case packet) and both Codex worktrees were not modified. No model was downloaded. Remove scratch with `rm -rf ~/docket-ea3/data ~/docket-ea3/raw`.
