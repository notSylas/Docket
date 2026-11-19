# E-A4 pre-registration (design checkpoint; the comparison has NOT been run)

Date: 2026-11-19. Branch `e-a1-retrieval-ladder` (E-A1, E-A2, E-A3 commits preserved). Retrieval only. No production change. KAG-lite stays disabled by default; no outcome of this study enables it. This document is committed before any retrieval query of either arm is issued. The only index built so far is the baseline index (`base`), needed to validate gold spans against chunk text; no query has been run against it.

## 1. Question and design
Does unchanged KAG-lite improve all-required-evidence Recall@12 over the existing hybrid retriever on an independently built, deliberately activation-stressing set of contract-clause questions, without material regression in any user-important subgroup?

Design: paired, two arms (A30 baseline, K30 KAG-lite), identical indexes except the additive graph tables, identical queries, pool 30 per leg, final 12, embedding `qwen3-embedding:0.6b`. Four ingests: `base`, `kag` (primary pair) and independent second ingests `base2`, `kag2` (replicate pair). N = 188 questions over 102 contracts, at most 2 per contract.

## 2. Statistical design
**Primary endpoint:** all-required-spans Recall@12 (document-aware: a chunk is evidence only if it contains the span and belongs to the gold document), binary per question, K30 minus A30, primary ingest pair.

**Units.** The question is the unit of the primary test, but questions from one contract are not independent (86 contracts hold 2 questions). Inference is therefore reported at two levels, and **both must agree** for a confirmed benefit: (a) question-level exact two-sided McNemar test; (b) contract-level exact sign-flip test on per-contract net differences (gains minus losses; contracts with net 0 carry no information). The contract-clustered bootstrap is reported as a sensitivity interval only.

**Discrepancy reconciled (E-A3).** E-A3 reported a bootstrap interval for the difference of [+0.014, +0.139] next to an exact p of 0.0625. They do not conflict: with 5 gains and 0 losses the percentile bootstrap can only resample gains, so its lower bound stays above 0 unless a resample contains no gain at all (probability 0.6%); it cannot express uncertainty about the unobserved loss rate and is anti-conservative with so few discordant pairs. The asymptotic McNemar test (p = 0.025), the Tango score interval ([+0.015, +0.152]) and the mid-p test (0.031) are in the same family and also lean significant at 5 discordant pairs; the exact test (p = 0.0625) and the exact Clopper-Pearson interval for the gain share ([0.478, 1.000], which contains 0.5 exactly when p > 0.05) are the conservative, discrete counterparts. **Policy for E-A4:** the exact test and exact interval decide significance; the Tango and bootstrap intervals describe effect size and never decide. `ea4_stats.py` implements all of them and the frozen report prints all of them.

**Practical thresholds (fixed now).** Practical benefit: net gain >= max(6 questions, 3% of N). Acceptable regression: losses <= max(3, 2% of N) and losses <= one third of gains. Replicate ingest pair: net >= max(3, 1.5% of N). "No meaningful benefit" can only be claimed if the entire 95% Tango interval of the difference lies below +0.03.

**Multiplicity.** One primary endpoint, one primary comparison, no secondary endpoint is decision-bearing except the guards below. Subgroup and diagnostic tables are descriptive.

**Power (simulation, assumptions stated in `ea4_power.py`/`ea4_power.md`).** Rates from E-A1..E-A3: conditional gain given activation 0.08 (pessimistic), 0.116 (E-A3), 0.17; conditional loss 0 to 0.04; style activation from E-A3 (named 0.72, filename 0.84, title-only 0.18) and assumed 0.60 for same-company-family and 0.15 for company-unnamed-dated; activation correlated within a contract (rho 0.6), gain probability heterogeneous across contracts. The designed style mix lowers expected activation to about 0.50, so the marginal expected net gain is roughly 4 to 6 pp even if KAG-lite's conditional benefit equals E-A3's. Probability that the full statistical rule (question-level p, contract-level p, practical net, loss tolerance) is met:

| conditional gain q | conditional loss l | expected net (pp) | N=150 | N=188 | N=240 | N=280 |
|---|---|---|---|---|---|---|
| 0.116 | 0.0 | 5.8 | 0.84 (0.87) | 0.95 (0.96) | 0.97 (0.99) | 0.98 (1.00) |
| 0.116 | 0.01 | 5.3 | 0.66 (0.70) | 0.79 (0.82) | 0.89 (0.92) | 0.94 (0.95) |
| 0.116 | 0.02 | 4.8 | 0.49 (0.54) | 0.59 (0.65) | 0.74 (0.80) | 0.81 (0.87) |
| 0.08 | 0.0 | 4.0 | 0.51 (0.55) | 0.73 (0.76) | 0.75 (0.92) | 0.80 (0.96) |
| 0.08 | 0.01 | 3.5 | 0.32 (0.36) | 0.50 (0.54) | 0.56 (0.67) | 0.62 (0.76) |
| 0.17 | 0.01 | 8.0 | 0.91 (0.93) | 0.96 (0.98) | 0.99 (1.00) | 0.99 (1.00) |


Type I error (no true effect) stayed at or below 0.013 in every cell tested. Minimum detectable effect at 80% power with a 1% conditional loss rate:

| N | smallest conditional gain q | marginal net gain it implies (pp of all questions) | expected gains / losses |
|---|---|---|---|
| 150 | 0.17 | 8.0 | 12.8 / 0.7 |
| 188 | 0.12 | 5.5 | 11.3 / 0.9 |
| 240 | 0.12 | 5.5 | 14.5 / 1.2 |
| 280 | 0.10 | 4.5 | 14.0 / 1.4 |


**150 questions would not have been enough** (about 0.66 at the E-A3 point estimate with a 1% loss rate, 0.32 under the pessimistic gain rate). The built N = 188 reaches about 0.79 under the central assumptions, 0.59 if KAG-lite loses 2% of the questions it touches, and 0.50 under the pessimistic gain rate. **An INCONCLUSIVE outcome remains a realistic result and is a defined outcome, not a failure of the design.**

## 3. Independent benchmark (manifest `ea4_manifest.json`, sha256 `c088bb29b993c751832881cdc078cd9b770cfb707753e7aaa2834436fffa9109`)
- **Source:** CUAD v1 (The Atticus Project, CC BY 4.0), zip sha256 `88b694d99007d39777fa44cd72daf8297773d285dc3eab0091ba32078888d18e`. Library of 300 documents, tree sha256 `ecd37ee8327e2c4b7d42731585b18a4e546652bbf25c308ad059fe55371dc709`, per-file sha256 in the manifest. Scratch copy at `~/docket-ea4/corpus/lib300` (outside Git).
- **Library composition:** 124 target contracts plus 176 distractors; 50 documents are PDFs (25 targets, 25 distractors, original CUAD files, parsed by Docling) and the rest plain text, so the PDF path is exercised with format-matched distractors. 43 questions target PDFs, 145 target text.
- **Independence verification (computed by the build script):** targets that were ever an E-A1/E-A2/E-A3 question target: 0; target companies shared with any earlier question target: 0. **Tier 1** (file and company never in any earlier library): 69 target contracts, 109 questions. **Tier 2** (contracts that appeared only as distractors in the E-A2/E-A3 libraries, or whose company did, but were never question targets and whose company was never a question target): 55 target contracts, 79 questions. The fresh pool is exhausted by this study: only 69 CUAD contracts were wholly fresh. Distractors: never_in_any_library: 12, previous_distractor_only: 164. KAG-lite was never modified between E-A1 and E-A4, so no contract was used for tuning; Tier 2 is flagged because earlier experiments saw aggregate results over libraries containing those files.
- **Questions (188, mechanically built from CUAD expert annotations; not reviewed by any Docket human):**
  by handle style: named_family: 44, named_plain: 32, exact_filename: 38, title_only: 35, company_unnamed_dated: 39; by phrasing: formal: 95, colloquial: 93;
  by clause category: Agreement Date: 17, Anti-Assignment: 24, Audit Rights: 20, Cap On Liability: 1, Effective Date: 20, Exclusivity: 16, Expiration Date: 15, Governing Law: 24, Insurance: 19, Non-Compete: 13, Renewal Term: 6, Termination For Convenience: 13.
  Styles: `named_plain` company named and no same-company document in the library; `named_family` company named with 1+ same-company documents in the library (26 families; ambiguous-entity cases, disambiguated by title); `company_unnamed_dated` no company name, document identified by title and agreement date taken from the annotation; `title_only` a unique title naming no party; `exact_filename` the exact file name. Phrasing is half CUAD wording and half colloquial/ambiguous terminology. Style quotas were 40/56/48/48/48 (240 questions); every style fell short of its quota (32/44/39/35/38, total 188) because valid candidates ran out, and the quotas were not relaxed or back-filled.
- **Hard cases (mechanical flags, descriptive subgroups):** similar clause elsewhere (6-word-shingle Jaccard >= 0.5 against any chunk of another document): 7; sibling document with the same clause category: 34; sibling with a conflicting value for the same clause: 12; company name mentioned in other documents: 13. These subgroups are too small for guarded inference (n < 15 to 20) and are reported descriptively.
- **Gold-evidence validation (all passed):** every gold span is verbatim inside an indexed chunk of its gold document (PDF spans validated against Docling chunks); every document handle identifies exactly one library document; spans are unique to the gold document except 9 questions whose span also occurs in 1 to 5 other documents (kept, flagged `span_shared_with_docs`, scored document-aware, so the other documents cannot be credited); 104 date-clause candidates were dropped for lack of a sufficiently unique span (listed in the manifest), a stated bias toward distinctive clauses.
- Cross-document questions are **not** included (KAG-lite does not implement them; E-A2 showed the plan never fires on them). Unanswerable questions are not used.

## 4. Frozen implementation
- **Code:** `backend/src` tree `1e6509bb3cdefa2a9cdec349637d769bae8ed27f`, identical to `rust-app:backend/src`. File hashes (sha256 prefix): `hybrid.py` 239e1dbed3de208a, `kag.py` e9f644b90db5d44d, `service.py` c7832c016d582c1c, `config.py` bc1672a618f69451, `index/context.py` 340518a4bd610213, `chunker.py` f325f378d3721a1c. 201 existing unit tests for hybrid/RRF/KAG pass on this tree.
- **Arm A:** `hybrid_search(top_k=12, pool_k=30)` with defaults: `qwen3-embedding:0.6b`, RRF, chunk 512 tokens / 40-word overlap, `embed_query_instruct` off, `doc_routing`, `field_lookup`, `family_latest`, `compute_stage`, visual index all off.
- **Arm B:** arm A plus `QueryService._kag_scope` executed unchanged (soft scoping fused with the global pool); graph built at ingest with `DOCKET_KAG_SCOPING=on` on `kag` and `kag2` only.
- **Forbidden during the study:** any change to entity extraction, graph matching, fan-out, scoring, routing or chunk selection; any reranker, new model, GraphRAG framework or CAG. Both arms see identical source scope (one source, all active, one version per document), corpus bytes, retrieval settings and final context budget (12).
- **Analysis code frozen:** `ea4_stats.py`, `ea4_report.py` (already smoke-tested on the E-A3 outputs, reproducing its numbers and classifying it INCONCLUSIVE under these rules), `ea4_collect.py`, `ea4_common.py`. Later edits to analysis code are bug fixes only, listed as amendments with a reason; no criterion may change.

## 5. Decision rules (all fixed now; `ea4_report.py` evaluates them mechanically)
**CONFIRMED BENEFIT** only if all hold:
C1 exact two-sided McNemar p < 0.05 with gains > losses (primary pair). C2 contract-clustered exact sign-flip p < 0.05. C3 net >= max(6, 3% of N). C4 losses <= max(3, 2% of N) and <= gains/3. C5 replicate pair net >= max(3, 1.5% of N). C6 subgroup guard: in every guarded subgroup (handle style, format, tier, family, hard-case flags with n >= 20; clause category with n >= 15) losses minus gains <= 1 (categories <= 2) and losses <= 3, and when the KAG plan is inactive the absolute net change is <= 1. C7 Tier-1-only sensitivity: gains > losses. C8 zero authorization violations and zero graph-provenance violations in all arms and both KAG ingests. C9 KAG extra latency p50 <= 0.10 s and p95 <= 0.25 s. C10 ingest wall overhead <= 15% versus the mean of the two baseline ingests, SQLite growth <= 15%, peak RSS growth <= 20%.
**HARM:** losses minus gains >= max(4, 2% of N), or exact p < 0.05 with losses > gains.
**NOT CONFIRMED:** C1 to C3 met but any of C4 to C10 failed (including an aggregate gain that hides a subgroup regression).
**NO MEANINGFUL BENEFIT:** the whole 95% Tango interval of the difference is below +0.03.
**INCONCLUSIVE:** anything else, including a positive but non-significant result. A non-significant result is never reported as equivalence.
**No outcome of this study is an enablement decision.** A CONFIRMED BENEFIT would justify designing a rollout and further validation (real documents, end-to-end answers, human labels); it would not justify a production change on its own, and an aggregate significance never overrides C6.

## 6. Required analysis (all in the frozen report)
Primary Recall@12; candidate-pool recall; ranking versus candidate-generation (chunk-level and document-level) failures; source precision and top-1 correct document (version correctness not applicable: one version per document); KAG activation by query type; gains and losses by style, clause category, format, tier, family and hard-case flag; every changed outcome with mechanism (discovery, ranking, displacement; entity or clause match; plan documents equal gold document); latency and indexing cost; authorization and graph-provenance checks; contract-clustered sensitivity; baseline ingest-to-ingest variability.

## 7. Runtime and resources (estimate for the remaining run; measured on this machine in E-A2/E-A3 and the E-A4 base ingest)
| item | estimate |
|---|---|
| base ingest (done during construction, reused as `base`) | 1,416 s wall, 7,854 chunks, 220 s embedding GPU, peak RSS parent 1.9 GB / parse child 5.7 GB, 167 MB |
| remaining ingests `kag`, `base2`, `kag2` | about 24 to 26 min wall each (about 75 min total, CPU-bound Docling on 50 PDFs); about 220 s embedding GPU each |
| query phase (188 questions x 4 indexes, KAG scoping on two) | about 3 to 5 min; peak RSS about 1.2 GB |
| Ollama (GPU) time | about 660 s ingest + 100 s queries + 220 s already used = about 17 min of a 60-minute budget (ledger `~/docket-ea4/gpu_ledger.json`, hard stop 3300 s); VRAM about 3.6 GiB (embedding model only); no generation model, no reranker, no downloads |
| disk | about 0.7 GB indexes plus 21 MB corpus plus 15 MB PDFs, all in `~/docket-ea4` |
| wall total | about 90 minutes unattended |

## 8. Risks to independence and validity (stated before the run)
1. **Prior overlap.** 79 of 188 questions target Tier 2 contracts that were distractors in E-A2/E-A3; C7 requires direction-consistency on Tier 1 alone, and the report shows both.
2. **Exhausted fresh pool.** Only 69 wholly fresh contracts existed; after this study CUAD has no untouched contracts left. Any further confirmation needs a different corpus.
3. **Repeated contracts.** 86 contracts hold two questions and 26 company families put sibling documents in the library; addressed by the contract-level test C2 and the clustered bootstrap, but effective sample size is below N.
4. **Same domain and builder.** CUAD is the corpus KAG-lite was developed on; the question templates share the E-A1..E-A3 slice builder. This tests unseen documents, not a different domain.
5. **Designed mix.** The style mix was chosen after seeing E-A3's activation weakness, to expose it. Overall percentages describe this mix, not real usage; per-style results are the portable finding. Activation assumptions for two styles are unmeasured.
6. **Labels.** Mechanical conversion of expert annotations; biased toward distinctive spans (see section 3); no Docket human reviewed them. Retrieval of annotated evidence is not answer accuracy.
7. **Small subgroups.** Hard-case flags (7 to 34 questions) are below the guard threshold; a regression there could go undetected.
8. **Ingest variability.** Two independent ingests differ in final-12 ordering for some questions (E-A3: 8 of 72 sets); pass/fail outcomes were stable. The replicate pair and cross-pairs quantify this.
9. **Concurrent work.** Codex C6 UI work shares `docs/` and `evals/` directories only; this study touches neither the UI worktree nor production code.

## 9. Run plan after authorization (not yet executed)
```sh
cd evals/suites/experiments; export DOCKET_DATA_DIR=$HOME/docket-ea4/tmp-home PYTHONPATH=<repo>/backend/src
for ix in kag base2 kag2; do $PY ea4_collect.py ingest --index $ix; done
$PY ea4_collect.py query --out ~/docket-ea4/out/collect.json
$PY ea4_report.py --collect ~/docket-ea4/out/collect.json --ingest-dir ~/docket-ea4/out --manifest ea4_manifest.json --md ea4_results_full.md
```
