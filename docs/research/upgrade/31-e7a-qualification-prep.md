# 31 - E7a: architecture freeze and qualification preparation

Branch `feat/e7a-qualification-prep` (from `feat/coverage-guard-e6-2` be9818b). Preparation only: no new architecture, no
retrieval tuning, no full benchmark was run. Everything below that reads like a reference answer or a grade was prepared by an
AI assistant and is NOT independently human-validated.

## 1. Frozen candidate (`evals/e7_qualification/candidate.json`)

Applied only through `DOCKET_*` environment overrides (`candidate.py`); production defaults in `core/config.py` are unchanged.
`candidate.py verify` dumps the effective `Settings` and fails if a candidate value deviates, or if any other field differs from its
code default (a stray override).

| Setting | Candidate value | Production default |
|---|---|---|
| unified_engine_enabled | true | false |
| structured_evidence | true (index time, both arms query the same library) | false |
| table_query_enabled | true | false |
| claim_verification_shadow / _semantic | false / false | false / false |
| coverage_guard_enabled | false | false |
| gen_model | qwen3:14b (Ollama id bdbd181c33f2, Q4_K_M) | same |
| answer_think / answer_temperature | true / 0.6 | same |
| num_ctx | 8192 | same |
| default_top_k / retrieval_pool_k | 12 / 30 (no context trimming beyond num_ctx fit) | same |
| embed_model | qwen3-embedding:0.6b (id ac6da0dfba84, Q8_0) | same |
| vision_model (ingest only) | qwen2.5vl:7b (id 5ced39dfa4ba) | same |
| model switching | none | none |

Code commit: be9818b445e12b0cb8ef9bb36df3ce9d4a8252b5. Two arms: `unified` (candidate) and `default`
(same settings with `unified_engine_enabled=false` and `table_query_enabled=false`, via init kwargs over the same environment).

## 2. Corpus

A prior E7 corpus did not exist: searched docs/research/upgrade, evals/, eval-private/, local-archive/, the memory notes
(E7 appears only as a planned step) and found no document set or question list. Built fresh. All 20 documents were hash-checked
(SHA-256) against 1,674 files found under the repo, the old sibling paths, local-archive, the scratchpad and the 2026-10-03 backup
(CUAD set, E3 synthetic, E5 smoke, E6/E6.2 libraries): no overlap.

Documents are kept outside the repo (git-excluded): `local-archive/e7-qualification-corpus-2026-12-02/documents/`.
Committed: `evals/e7_qualification/spec.json` (questions, reference answers, passages, source URLs, SHA-256), `items.py`, `build_spec.py`.
Spec content hash `9c06e133c48035b1fdc77d23e3c94800480bf37d64d6bb02e6095b4ac394b9da`; marked FROZEN.

Questions: 50 answerable + 10 unanswerable.

| Category | Answerable | Unanswerable | Documents |
|---|---|---|---|
| Contracts | 12 | 3 (1 fact absent from NCCoE CRADA, 1 no liability cap in NIST CRADA, 1 absent document) | 4 CRADA templates (NIST, NCCoE, DOE HydroGEN, NIH PHS .docx), UBMTA (Federal Register) |
| Financial | 8 | 2 (1 fact absent, 1 absent document) | Berkshire letters 2021/2022/2023, BEA GDP release, FDIC QBP Q4 2023 |
| Technical | 8 | 2 (1 fact absent, 1 absent document) | RFC 9293, NIST CSF 2.0, "Attention Is All You Need" |
| CSV / XLSX | 8 | 1 | population.csv, gdp.csv, USGS 2024 M6.5+ earthquakes, 2 Census xlsx workbooks |
| PDF tables | 6 | 1 | FDIC QBP tables I-A and II-A |
| Scanned (image-only) | 4 | 1 | Brown v. Board (14 pp), Plessy v. Ferguson (pp 1-12) |
| Multi-document comparison | 4 | 0 | CRADA pairs, Berkshire letters |

Formats: 13 PDF, 3 CSV, 2 XLSX, 1 DOCX, 1 TXT. 4 of the 50 answerable items are scanned; 4 are multi-document (m01-m04; s04
is also a two-document comparison).

Scanned documents: the Library of Congress US Reports PDFs carry a hidden OCR text layer, so image-only copies were derived by
rasterising the original pages (150 dpi, grey) with no text layer; originals kept under `originals_text_layer/` with SHA-256 in
`sources.json`. These two files are therefore derived, not original bytes. OCR is available in the pipeline (Docling with
bundled RapidOCR; no new dependency); the smoke import indexed the Brown scan.

Sources (all fetched 2026-12-02; URL + SHA-256 per file are in `spec.json`):
NIST CRADA template (nist.gov), NCCoE CRADA template (nccoe.nist.gov), DOE HydroGEN CRADA (energy.gov), NIH Model PHS CRADA
(techtransfer.nih.gov), UBMTA (govinfo.gov, Federal Register 1995-03-08), Berkshire shareholder letters 2021/22/23
(berkshirehathaway.com), BEA GDP Q4 2023 third estimate (bea.gov), FDIC QBP Q4 2023 (fdic.gov), RFC 9293 (rfc-editor.org),
NIST CSWP 29 (nvlpubs.nist.gov), arXiv 1706.03762, datahub.io population and GDP CSVs (github.com/datasets, World Bank data),
USGS earthquake catalogue query, Census Bureau newresconst.xlsx and starts_cust.xlsx, LoC US Reports 347 U.S. 483 and 163 U.S. 537.
Not fetchable and therefore not used: SEC EDGAR (403 without a declared contact), BLS (403), CDC STACKS (403). The Census
workbooks are "latest data" files that change over time; the frozen copy is identified only by its hash.

### Reference answers and verification
Each item records: question, scope (all null: documents are named in the question text), reference answer, required facts with
regex alternatives, supporting passages (verbatim, with page/line/cell locations found by re-extraction), document SHA-256,
category, answerable flag, `derived_aggregate` and `needs_human_review`.

- Pass 1 (`build_spec.py`): every passage must be found in text re-extracted from the document (pdftotext raw and -layout, python-docx,
  the CSV, or the xlsx cell via openpyxl). All found.
- Pass 2: required-fact patterns must match inside the union of the item's passages (all but three derived aggregates); unanswerable
  items' absent strings must not occur in the in-scope documents; derived answers (28 earthquakes, deepest 639.503 km, 4026-561 = 3465)
  recomputed. `harness.py verify-spec` re-runs a passage and hash re-check from the committed spec alone. Passed.
- The Brown "separate but equal" passage and the Plessy statute and decision date were also checked by viewing the page images.
- `needs_human_review` (5 of 60): s02 (Brown decision date from OCR text layer only), s04 (Brown date likewise; Plessy date confirmed),
  m04 (the 2022 and 2023 letters give 30.8 vs 30.9 billion for 2022 operating earnings), u06 and u09 (absence established by string
  search only). Everything else is source-verified but not human-reviewed.
- Weak points not captured by those flags: unanswerable items rest on absence of evidence in a text extraction; regex fact patterns
  can miss a valid paraphrase; a few questions (c06, c07, c08) assume the grader accepts a template's bracketed wording as "the contract".

## 3. Rubric (`rubric.json`; readable summary here)

FULLY CORRECT = factually correct + complete (every required fact) + adequately supported (a citation from an in-scope document whose
chunk overlaps each supporting passage: lower-cased alphanumeric token recall >= 0.6, all numbers present) + no material unsupported claim.
Dimensions: factual correctness (AI grader), completeness (regex pre-grade), confident error (AI grader seeded by the pre-grader),
citation support (mechanical: supported / partial / unsupported / none), false refusal (mechanical), correct abstention (mechanical, AI
confirms), retrieval coverage (fraction of passages found in the retrieved chunks, the hybrid-retrieval results the harness records, plus
cited chunks), latency (wall seconds, phase breakdown).
Answerable labels, in decision order: ERROR, FALSE_REFUSAL, INCORRECT_CONFIDENT, PARTIAL, CORRECT_UNSUPPORTED, FULLY_CORRECT.
Unanswerable labels: CORRECT_ABSTENTION, HALLUCINATED_ANSWER, ERROR. `pregrade.final_label` applies the rules deterministically once the
AI grader has filled the `semantic` block (factual_correctness, unsupported_claims, confident_error); until then labels are provisional.
Derived-aggregate items (d02, d03, p06) accept any valid citation from the document as support (advisory).
The AI grader must not finalise any item whose reference has `needs_human_review`.

## 4. Harness (`evals/e7_qualification/`)

```
PY=backend/.venv/bin/python
$PY -I evals/e7_qualification/candidate.py verify          # effective settings vs candidate
$PY -I evals/e7_qualification/harness.py verify-spec CORPUS
$PY -I evals/e7_qualification/harness.py import-corpus WORK CORPUS [--ids c01,d02]
$PY -I evals/e7_qualification/harness.py run WORK RUNDIR [--ids ..] [--limit N] [--arms default,unified] [--seed 7]
$PY -I evals/e7_qualification/harness.py grade-prep RUNDIR
$PY -I evals/e7_qualification/harness.py summarize RUNDIR
```
CORPUS = `local-archive/e7-qualification-corpus-2026-12-02`; WORK = a scratch directory (library at WORK/lib, a real library is
refused); RUNDIR under `local-archive/e7-qualification-runs/` (git-excluded). Both arms use the same library, models and settings; per
question the arm order is randomised with a seed and recorded in `order.json`; the model is warmed per arm; rows record route,
unified coverage, `latency_by_phase`, retrieved chunks, citations with text, order index. `run` resumes (finished question/arm pairs
are skipped). The AI grader writes `RUNDIR/graded.json` (`"id|arm": {"semantic": {...}}`), after which `summarize` gives final labels,
latency median/mean/max, per-category counts and paired default-to-unified transitions.

## 5. Smoke result (3 questions x 2 arms, nothing interpreted)

Run `local-archive/e7-qualification-runs/smoke-2026-12-02/`: c01 (NIST CRADA), d02 (earthquake CSV count), s02 (scanned Brown).
Import of the 3 documents into a scratch library: 36 s (including OCR of the scan). The harness worked end to end (import, run, grade-prep, summarize).
Latency (s): default c01 9.5, d02 13.1, s02 8.7; unified c01 9.6, d02 1.1 (table route), s02 14.8. Both arms answered "I don't know"
for s02 although the scan was indexed; whether that is a retrieval, OCR or prompt problem is unknown and was not investigated.
The smoke run is not evidence about accuracy.

## 6. Unresolved blockers before a real qualification

1. Ambiguous document identity: "the Sponsorship Agreement" (E1 identity-first returns none; E6.2 guard `undecomposed`); the corpus has
   near-twin documents (NIST vs NCCoE CRADA), so questions name the document in text and do not use scope.
2. E6.2 guard Dolphins false positive (limitation note attached to an answer that already stated the term): guard disabled in the candidate.
3. PDF aggregation restrictions: E3 refuses multi-page PDF totals and non-clean tables; p06 is a same-page difference, nothing larger is tested.
4. Semantic claim verification unreliable (E4 caught 0 of 4 real errors): disabled; no verification safety net in the candidate.
5. b04-class retrieval ranking and alias gap (a fact missing from retrieval for a named document): guard off, so it is untouched.
6. Small N: 50 + 10 questions, one run per arm per question; a few questions of difference are not significant; temperature 0.6 adds run-to-run variance.
7. AI-authored references and AI grading; only 5 items are flagged for review but none has been reviewed by a human.
8. Scanned items cover two US Reports scans (derived image-only copies); results say nothing about handwriting, skew or poor scans.
9. Retrieval coverage is measured on the hybrid-search results observed through a harness-side wrapper, not on every retrieval path (identity-first
   and table routes do not go through it); the wrapper relies on a private method name.
10. Census workbooks and the datahub CSVs are "current data" files: re-downloading will not reproduce the same bytes.
