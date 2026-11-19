# E-A4 results: powered independent confirmation of KAG-lite (executed 2026-11-19/20)

Executed exactly as pre-registered at `1831ec6` on `e-a1-retrieval-ladder` (branch, commit, clean tracked state, manifest sha256 `c088bb29b993c751...`, all 300 library file hashes and the library tree hash, the `backend/src` tree `1e6509bb` and the six key file hashes were re-verified before the run; baseline index intact: 7,854 chunks, SQLite integrity ok, 300 versions). No question, label, rule, threshold or KAG/retrieval code changed; no replacement questions; no amendment to the frozen analysis code. One descriptive script, `ea4_supplement.py`, was added after the run because the authorization requested exact tests for Tier 1, Tier 2 and each handle style; it decides nothing. Retrieval only; KAG-lite is not enabled anywhere.

## 1. Executive summary

**Verdict (pre-registered category): CONFIRMED BENEFIT.** All ten criteria were met. This is not an enablement decision and not evidence about generated-answer accuracy.

- K30 (KAG-lite) passes all required evidence in the final 12 for **119/188 questions versus 103/188 for the baseline (+16, +8.5 points)**: 18 gained, 2 lost, exact McNemar p = 0.0004, contract-clustered exact p = 0.0017. The replicate ingest pair gives 19 gained, 2 lost (p = 0.0002).
- **The benefit is concentrated where KAG-lite activates, which is only 103 of 188 questions (55%).** It helped when the question names a company (company-named: +7/0 and +8/0), helped modestly with exact file names (+3/-1, not significant), and **did nothing for title-only (0/0, activates on 5 of 35) or company-unnamed date-identified questions (0 gained, 1 lost, activates on 3 of 39)**.
- **No benefit on PDFs.** 43 questions target PDF documents: 0 gained, 0 lost (plan active on 17). All 18 gains are on text documents. The confirmation therefore rests on text-extracted contracts.
- **Tier 1 (fresh files and companies, 109 questions): +10/-1, exact p = 0.0117**, contract-clustered p = 0.031. Tier 2 (79 questions): +8/-1, p = 0.039, contract-clustered p = 0.0625 (not significant at the contract level on its own).
- **Both losses came from a misdirected plan** (the entity in the question matched a different contract); no loss occurred with an inactive plan. Zero authorization violations, zero graph-provenance violations, cost negligible (KAG +45 ms p50, +55 ms p95; ingest wall -3.1%, SQLite +8.0%, RSS +1.4%).

## 2. Pre-registered decision

| Criterion | Met | Observed |
| --- | --- | --- |
| C1 exact two-sided McNemar p < 0.05, gains > losses | yes | gained 18, lost 2, p = 0.0004 |
| C2 contract-clustered exact sign-flip p < 0.05 | yes | p = 0.0017 (17 contracts with a net change) |
| C3 net >= max(6, 3% of N) = 6 | yes | net +16 (+8.5%) |
| C4 losses <= 3 and <= gains/3 | yes | lost 2 |
| C5 replicate ingest pair net >= 3 | yes | +17 (19 gained, 2 lost) |
| C6 no material subgroup regression | yes | no guarded subgroup breached (closest: company-unnamed date-identified, lost 1 / gained 0, limit net loss 1) |
| C7 Tier-1-only gains > losses | yes | 10 gained, 1 lost |
| C8 zero authorization and graph-provenance violations | yes | 0 and 0 (both KAG ingests) |
| C9 KAG extra latency p50 <= 0.10 s, p95 <= 0.25 s | yes | 0.045 s, 0.055 s |
| C10 wall <= +15%, SQLite <= +15%, RSS <= +20% | yes | -3.1%, +8.0%, +1.4% |

Effect size and intervals (the exact test and exact interval decide; the others describe): d = +0.0851; exact p 0.0004 (mid-p 0.0002, asymptotic 0.0003); Clopper-Pearson 95% CI of the gain share [0.683, 0.988]; Tango 95% CI of d [+0.043, +0.137]; question-level bootstrap [+0.043, +0.133]; contract-clustered bootstrap [+0.037, +0.138]. The intervals now agree with the exact test, unlike E-A3, because there are 20 discordant pairs.

## 3. Primary and secondary metrics (all 188 questions, document-aware)

| Arm | all@12 | Wilson 95% | recall@5 | recall@10 | MRR | nDCG@10 | source precision@12 | top-1 gold document |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| A30 baseline | 103 (54.8%) | [0.48, 0.62] | 0.410 | 0.532 | 0.277 | 0.336 | 0.423 | 0.681 |
| K30 KAG-lite | 119 (63.3%) | [0.56, 0.70] | 0.489 | 0.612 | 0.326 | 0.393 | 0.457 | **0.654** |

Candidate-pool recall (baseline fused top-30, all spans): 0.660. **Baseline failures (85): 59 chunk-level candidate misses, 21 ranking misses, 5 document-level candidate misses.** KAG fixed 18 of 85: 11 by discovery (gold chunk was outside the 30-pool) and 7 by ranking. 67 baseline failures remain, including 5 whose right document never enters the pool.

Note the one metric that moved the wrong way: **top-1 chunk from the correct document fell from 0.681 to 0.654** while source precision@12 rose; KAG's scoped candidates sometimes put a chunk from a different (or sibling) contract first. Version correctness is not applicable (one version per document).

## 4. Tier 1, Tier 2 and combined (primary pair; replicate in `ea4_supplement.md`)

| Group | n | A30 | K30 | gained / lost | exact p | contract-clustered p | exact CI, gain share | Tango CI of difference |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Tier 1 | 109 | 58 | 67 | 10 / 1 | 0.0117 | 0.0312 | [0.59, 1.00] | [+0.028, +0.153] |
| Tier 2 | 79 | 45 | 52 | 8 / 1 | 0.0391 | 0.0625 | [0.52, 1.00] | [+0.018, +0.177] |
| Combined | 188 | 103 | 119 | 18 / 2 | 0.0004 | 0.0017 | [0.68, 0.99] | [+0.043, +0.137] |
| Replicate ingest, Tier 1 | 109 | 58 | 68 | 11 / 1 | 0.0063 | 0.0176 | [0.62, 1.00] | [+0.036, +0.164] |
| Replicate ingest, combined | 188 | 103 | 120 | 19 / 2 | 0.0002 | 0.0009 | [0.70, 0.99] | [+0.048, +0.143] |

The effect is similar in size in both tiers (+8.3 and +8.9 points) and also present on the wholly fresh files alone, which addresses the Tier-2 overlap risk. Tier 1 contains no same-company-sibling questions (those contracts are all Tier 2 by construction).

## 5. Results by query type (primary pair)

| Handle style | n | A30 | K30 | gained / lost | exact p | plan active | plan = gold document |
| --- | --- | --- | --- | --- | --- | --- | --- |
| company-named, no sibling | 32 | 17 | 24 | 7 / 0 | 0.0156 | 29/32 | 27 |
| company-named, same-company sibling(s) present | 44 | 26 | 34 | 8 / 0 | 0.0078 | 37/44 | 20 (most of the rest were multi-document plans) |
| company-unnamed, date-identified | 39 | 15 | 14 | 0 / 1 | 1.0 | 3/39 | 0 |
| title-only | 35 | 16 | 16 | 0 / 0 | 1.0 | 5/35 | 0 |
| exact filename | 38 | 29 | 31 | 3 / 1 | 0.625 | 29/38 | 26 |
| any same-company sibling present | 73 | 40 | 47 | 8 / 1 | 0.0391 | 44/73 | n/a |
| PDF gold documents | 43 | 25 | 25 | 0 / 0 | 1.0 | 17/43 | n/a |
| text gold documents | 145 | 78 | 94 | 18 / 2 | 0.0004 | 86/145 | n/a |
| plan inactive | 85 | 40 | 40 | 0 / 0 | 1.0 | 0/85 | n/a |

By clause category (n >= 13, guarded where n >= 15): gains concentrated in Audit Rights (+5/0), Insurance (+4/0), Governing Law (+3/-1), Anti-Assignment (+2/0), Non-Compete (+2/0); no category lost more than 1. Date categories (Agreement and Effective Date) already scored 16/17 and 18/20 at baseline and did not change. Hard-case flags (similar clause elsewhere 7, conflicting sibling value 12, entity mentioned elsewhere 13) are too small for inference: gained/lost 1/1, 0/0, 1/1.

Why the 85 inactive plans: 79 had "no entity named" (title-only and date-identified questions carry no company name), 3 "named entities share no document", 1 "too ambiguous", 2 list questions. For the questions that name a company the plan fires on 84-91% and usually (but not always) selects the gold contract.

## 6. Contract-clustered analysis and repeat ingests

- Contract-level exact sign-flip p = 0.0017 on 17 contracts with a net change ; the contract-clustered bootstrap interval for d is [+0.037, +0.138]. Clustering did not change the conclusion.
- **Repeat ingests:** baseline pass/fail identical on all 188 questions across the two ingests (final-12 chunk sets differ on 25 of 188 questions, unrelated to outcomes). KAG ingest 1 and 2 differ on 1 question (`ea4-governinglaw-curogroupholdingscor-59b5d0`: fail then pass; the baseline failed both), which is why the replicate shows 19 gains instead of 18. The two KAG graphs are identical in size (969 entities, 1,105 entity edges, 12,083 clause edges). Controls: the baseline on the KAG-built index and the second baseline ingest changed no outcome.

## 7. Per-query failure analysis

All 20 changed outcomes are listed with style, tier, format, category, baseline failure class, plan mode, whether the plan's documents equal the gold document, whether the gold chunk was clause-matched, and mechanism, in `ea4_results_full.md` (per-question outcomes for all 188 in `ea4_run_artifacts/ea4_per_question.csv`).

- **Gains (18):** 11 discovery (gold chunk outside the baseline pool; KAG's clause-focused search inside the named contract supplied it) and 7 ranking. In 12 of 18 the detected clause type tagged the gold chunk; in the other 6 (3 with a clause detected but the gold chunk untagged, 3 with none detected) entity scoping alone helped. In 4 of the 8 `named_family` gains the plan covered several same-company documents (multi mode) and still brought the right chunk in.
- **Losses (2), both misdirected plans:** (1) `governinglaw-adurobiotech` (exact filename, Tier 2): the plan's unique document was a different contract than the named file; a baseline gold chunk was displaced from the final 12. (2) `terminationforconvenience-separateaccountii` (date-identified, Tier 1): the plan's unique document was not the gold contract. No loss occurred when the plan was inactive (0 changes in 85).
- **Not helped (67 of 85 baseline failures remain unfixed; K30 fails 69 including the 2 new losses):** 30 of the 35 title-only and 36 of the 39 date-identified questions never activate the plan; 43 PDF questions saw no change; 5 failures are document-level misses KAG cannot fix.

## 8. Authorization, provenance, latency, indexing, resources

- **Authorization:** 0 chunks from a non-active or non-current version across all 6 arms and 188 questions. **Graph provenance:** 300 documents, 969 entities, 1,105 entity edges (920 with span evidence, 185 without), 12,083 clause edges, 0 orphan entities, 0 edges pointing at missing or other-version chunks, 0 out-of-range or empty spans, in both KAG ingests. Revocation and supersession were not exercised (one version per document).
- **Query latency (warm embedding model):** baseline p50 0.053 s / p95 0.061 s; KAG adds 0.045 s p50 / 0.055 s p95; total 0.097 s p50.
- **Indexing (four ingests, 50 PDFs, 7,854 chunks each):** wall 1,416 s (base), 1,432 (base2), 1,394 (kag), 1,365 (kag2): KAG -3.1% versus the baseline mean (baseline spread 1.1%, i.e. no measurable overhead); CPU about 8,100 to 8,300 CPU-seconds each; embedding GPU 217 to 221 s each; SQLite 63.7 MB versus 68.7 to 68.8 MB (+8.0%, the graph tables); data directory 167 versus 172 MB; peak RSS parent about 1.9 GB and largest parse child 5.7 to 5.9 GB in all ingests (+1.4%); query phase one process, VRAM about 3.6 GiB (embedding model only).
- **GPU budget:** 902 s (15 min) of the 3,600 s allowance (Ollama embedding only; no generation model, no reranker, no downloads). Total execution about 72 minutes wall.

## 9. Limits and what this does not show

- **Retrieval of CUAD-annotated evidence is not generated-answer accuracy.** No generation, no human correctness labels (0 of 20 pilot and 0 of 80 sheet items are labelled), no real-document test. The labels are mechanical conversions of expert annotations, not reviewed by Docket humans.
- **The confirmed benefit is conditional and uneven:** it exists for questions that name a company in text documents. It does not extend to PDFs (0/0, plan active on only 17 of 43), to title-only or date-identified questions, or to cross-document questions (not tested). The 8.5-point headline depends on the designed style mix; a real workload's mix would change it, and the per-style rows are the portable result.
- **Tier 2 overlap and the exhausted fresh pool:** 79 of 188 questions target contracts that appeared as distractors in earlier libraries; Tier 1 alone is significant. CUAD has no untouched contracts left.
- **Same domain and builder:** KAG-lite was developed on CUAD; this tests unseen CUAD documents, not another document family.
- **Mild harms to watch:** two misdirected-plan losses, and the top-1 correct-document rate fell 2.7 points. Small hard-case subgroups cannot rule out regression there.
- **PDF disparity is unexplained here:** whether the PDF no-effect comes from Docling's text, entity extraction on parsed PDFs or the smaller activation rate was not investigated and KAG was not tuned.

## 10. Recommendation

**Verdict: CONFIRMED BENEFIT, on the pre-registered terms. KAG-lite stays disabled by default and this experiment authorizes nothing.** What the evidence supports, in order:

1. **KAG-lite is a validated, low-cost retrieval improvement for company-named clause questions over text contracts** (replicated across three experiments and now significant with exact and clustered tests; zero authorization and provenance violations; about 45 ms; no indexing overhead).
2. Before any production consideration: an end-to-end answer-accuracy study with human labels, validation on PDFs and real documents (the 0/0 PDF result is a gap, not a pass), and an investigation of the misdirected-plan losses and the lower top-1 document rate.
3. The larger remaining headroom is unchanged by this result: 67 of 85 baseline failures remain unfixed, mostly questions where the plan cannot activate (no company name) and chunk-level candidate misses inside the right document. Those need different features (clause-driven scoping without an entity, better candidate generation); none were attempted here.

Stopping as instructed; no further experiment or KAG implementation was started.

## Reproduce and artifacts

Commands are in `ea4_preregistration.md` section 9. Outputs: `ea4_results_full.md` (frozen report), `ea4_supplement.md`, `ea4_run_artifacts/` (per-question CSV with no text, ingest cost records, verdict JSON, sha256 of all private run files including `collect.json` `ce955967cb27866b...`). The raw candidates and logs (`collect.json`, `*.log`) and the 0.7 GB of indexes remain in `~/docket-ea4`, outside Git, preserved. Only `~/docket-ea4` was written; no original CUAD data, user library, Codex worktree or production code was touched.
