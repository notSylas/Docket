# 51 - Source fidelity and full-system diagnostic (DQC-2 remains NO-GO)

AI-prepared. Not human-verified, not independent qualification, no 95% or production-readiness claim. Code commit 820d1b5 plus a one-line import-order fix to the diagnostic driver. Production defaults unchanged; all new behaviour is flag-gated, off by default. Commits 9aa28b5 and 8e05860 and all earlier results preserved.

## 1. Verified DQC-2 findings
- **25/30 claim**: not reproducible as stated. Live observations: g01, g02, g03, c04 pass; c03 attributes both figures; g05 transparent but strict fail; g04 and c02 fail. The rest are recorded-plan replays, not live reruns.
- **"22 more controls replayed"**: only 20 authorization/unanswerable controls exist and 4 were rerun live; the 22 was a miscount.
- **Authorization, instrumented**: every content-reader call logged on three libraries; 13 scoped controls, 0 reads, retrievals or citations outside scope, 0 forbidden documents touched, 0 real generative calls in the replay.
- **a03**: the source row "CONDITIONAL USE PERMIT" is a group heading with no other filled cell, so "empty" was unsupported; the guard now refuses (replay only, not rerun live).
- **Alternatives mechanism**: categories only from the same column of the authorized table; refused when the question names a value, shares a non-file-name word with the planner's pick, or any reading fails. No unauthorized source ever appears (tests). Weakness: only as good as the one plan the planner proposes.

## 2. Source-fidelity changes (flags off by default)
- Spreadsheet: gapped header bands and month-sequence years recovered under `heading_recovery`; no forward-fill, no invented headings, no dataset-specific code. g04 headings recoverable, but the planner still maps "CPI" to the wrong column: still fails.
- PDF (`pdf_format_marks`, existing pypdfium2, no new dependency): strikethrough detected from hairline paths and annotations, kept as an additive "[crossed out on the page]" note with page and box. Corpus scan found two false-positive classes (superscript under underline, typed dashes), fixed; 9 true hits remain. Legal effect is not inferred. c02 still fails: marked chunks are retrieved but the model gives an unsupported answer. **Regression risk: the last c02 output is a wrong-looking answer, not an abstention.**
- g05: J-D vs D-N is not defined in the file; a transparent note is shown, strict fail.
- c03: evidence disappears at fusion and top-12 cut (heading-only chunks outrank bodies); `table_heading_body_expansion` (retrieval, opt-in) targets this structurally.
- g01: representation limit on a wide sheet, not planner reasoning.

## 3. Diagnostic (30 selected reproducibly, now CONSUMED FOR DEVELOPMENT; other 70 quarantined)
Real `docketd` + real worker + Qwen3:14b, one attempt each, 29 generative calls of 45, flags = DQC-2 candidate. Graded by a separate context against AI-prepared references; **the grader did not open the source documents**, so references are unverified.

| Category | Run | Strict correct | False refusals |
|---|---|---|---|
| Unstructured | 6 | 6 | 0 |
| Spreadsheet/CSV | 6 | 1 | 5 |
| PDF table | 6 | 0 | 5 |
| Cross-document | 6 | 0 | 6 |
| Mixed | 3 | 1 | 1 |
| Follow-up | 0 of 3 | not run (daemon API has no history parameter) | - |
| **Total** | **27** | **8** | **17** |

Confident wrong: 0. Latency median 6.6 s, max 60 s (refusals are fast); no unauthorized citation, no integrity stop.

## 4. Desktop app (real egui app, real daemon/worker/model, scratch data)
Exercised: import of 3 files (CSV, PDF, CSV; all added, about 3.5 min), ask with answer, evidence inspector open on a cited record (shows document, location, stored passage, consistency status), an honest "I don't know" display. **Defect found**: closing the app mid-import (debug screenshot exit) leaves an orphaned daemon whose import stays "still running"; the next launch reports "another import is still running" and never progresses (15 min). **UI gap**: abstention shows "Reason: not recorded".
**Not exercised**: streaming display during generation, follow-up questions, cancel during inference, original-source navigation beyond the inspector, multiple-interpretation display, worker kill/recovery in the GUI (no GUI automation beyond debug hooks and one screenshot per launch; daemon-level recovery is covered only by stubbed e2e tests).

## 5. Dominant failure mechanisms
1. Table-path refusal (14 of 19 failures): "could not be turned into a supported table calculation" on spreadsheet, PDF-table and all cross-document questions. 2. Retrieval (2). 3. Parsing/model reading (2). Unstructured text path is healthy (6/6).

## 6. Recommendation
No integrated candidate is ready. Next: one targeted investigation of why the planner/plan checks refuse cross-document and PDF-table questions (recorded plans for the 17 are in `evals/dqc2/diag_results.jsonl`), on a new unexposed set; the consumed 30 and tuned 30 controls cannot qualify it. Fix the orphan-daemon import state and add a refusal reason to the UI.
