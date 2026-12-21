# 42 - Intelligence architecture challenge: intent-first prototype and decision

Code: `7094816` (E1/E2 extraction fixes) and `7abfc48` (isolated prototype `services/query/intent_exec.py`, not wired, no flags). Docs 37-41 unchanged. Data: `local-archive/accuracy-diagnosis-2026-12-04/proto/` (stub intents written before retrieval was inspected, `live.jsonl`, `budget.json`, deterministic tables). **References and grades are AI-prepared: provisional. One sample per question; 8 live questions are anecdote, not a rate.**

## What the code review found (duplicated or defective parts)
- About five overlapping "is this a numeric/table question" rule sets (keyword signals, route classifier, plan validation, numeric contract, thinking eligibility), re-run several times per question.
- The numeric contract's terminal "final limitation" turns *any* failed table plan into a refusal, including prose questions whose answer is in text (a10, a12).
- No check that retrieved evidence contains what the question needs before generation; near-duplicate noisy context is passed through.
- About 30 flags in the query path; citation warnings turn answers into abstentions.

## Extraction (EIA and BEA)
- **EIA xlsx: parser output was sufficient, the transformation was wrong.** Chunks were labelled with the A1 title row instead of the header band (E1) and "Year 2025"-style section rows had no role or parent (E2). Fixed in `7094816`: d14's seven reference cells now all reach the evidence (1/7 before); d15's difference through the real chain returns 116395 (needed one engine fix: numeric section labels). Existing workbooks need `--rechunk`.
- **BEA PDF: mixed.** Table 4 block headings/units/caption are lost by the transformation (recoverable), but BEA 2024_06 page 6 Table 1 is scrambled *by the parser* (E4): information is lost. `pdftotext -layout` recovers d20, d22, d26 correctly; pdfplumber, PyMuPDF and camelot are not installed. Minimal comparison to run once approved: `pdftotext -layout` against current Docling output on those three pages (no install needed), then pdfplumber on the same pages (small install, needs approval).
- d14 (multi-row sum) is not expressible in the closed plan set (no multi-row sum, no `in`).

## Prototype (what was built)
One typed intent call (think off, JSON, T 0) over a catalog of in-scope documents only -> `{documents, mode, needs, simple}` with deterministic repair; table mode runs the existing `TableQuery`, and anything short of damaged/ambiguous data **continues on the text path**; text path checks each need against evidence, makes at most 2 recovery retrievals, caps evidence at 8 chunks, one answer call with the production prompt, thinking off iff `simple`. Authorization by construction. 25 unit tests pass; 58 pass with the xlsx suites.

## Live comparison (8 questions, 20 of 20 generation calls used; baseline = checkpoint `raw.jsonl`)
| Q | Baseline | Prototype | Calls (base/new) | Time s (base/new) |
|---|---|---|---|---|
| a10 | refusal ("no supported table operation") | **correct** (8 of 25), cited | 1/3 | 0.7/20.1 |
| a12 | refusal | **correct** (54%, 81 to 125), cited | 1/3 | 0.3/16.0 |
| c16 | "range not stated" | **correct** (4.5-4.75, 4.65), cited | 1/2 | 53.3/13.6 |
| e05 | wrong (Mozilla only, no indemnity) | **partial**: EPL correct; MPL part adds an unsupported "direct damages" claim | 1/2 | 19.9/25.0 |
| d22 | -0.2, confident wrong | **0.2, confident wrong** (BEA table scrambled; extraction issue) | 1/3 | 40.9/8.1 |
| e09 | wrong, confident | "not specified" for the control-frame limit (the 6455 need stayed uncovered after recovery: retrieval gap); false refusal rather than confident error | 2/2 | 54.8/60.8 |
| d13 (control) | correct, deterministic | **regression**: planner built a "United States" plan (wrong row), validator refused it, text fallback answered "I don't know" | 2/3 | 20.3/5.8 |
| c17 (control) | correct | correct, same | 1/2 | 12.8/14.6 |

Strict correct on the 8 questions: baseline 1 (c17) -> prototype 4 (a10, a12, c16, c17); partial 1; one control regressed. Not run live (budget): d14, d15, d20, d26, d01, b01, d13-class tables beyond one control. d14 and d15 are covered deterministically only (evidence and oracle plan); d20 and d26 are parser-bound; no authorization violations in any of the 8 (citations only from in-scope documents; the intent call never saw others). Median time over the 8: 20.1 s baseline, 15.3 s prototype, generation calls 10 to 20 (intent call adds one per question; a failed table plan that falls back adds a planner call).

## Decision
- **Keep:** retrieval, structured evidence, `TableEngine` and deterministic execution, plan validation, citation validation, adaptive thinking rules (the intent call's `simple` flag is not better evidence than the existing rules).
- **Simplify/replace:** the terminal numeric contract (make non-damage failures fall through to text), and the repeated keyword signals; scoping retrieval to the intent-chosen documents did cut distractors (d22 3 docs to 1, e09 22 chunks to 8).
- **Do not adopt the full intent layer now.** The gain is real but narrow and comes from two cheap changes, not from semantic planning: (1) non-terminal fallback to text when a plan is `unsupported`/`plan_mismatch`/`unknown_column` (a10, a12), and (2) cleaner, scoped evidence (c16, e05 partly). The extra intent call costs about 2 s and a generation call per question, adds a failure mode (d13), and did not touch the real blockers: parser damage (d22, d26, d20), retrieval gaps (e09), unexpressible aggregates (d14), unsupported model additions (e05).
- **Smallest implementation path (if continued):** (a) restrict the numeric contract's terminal rule to damaged/ambiguous data; (b) keep E1/E2; (c) run the `pdftotext -layout` vs Docling comparison on the BEA pages; (d) add a multi-row sum/`in` operation or route d14-type questions to text with the new chunks; (e) evidence-need coverage check as a retrieval diagnostic only. Then a fresh question set, because the 120 are now development data.
- **Verdict:** meaningful but modest advantage on 3 of 8 questions; not enough to justify the intent layer as an architecture. Stop that path; do (a)-(e). Release remains NO-GO; no 95% claim.
