# 49 - DQC-1 integrated candidate qualification: NO-GO at the control block

All references, audits and grades are AI-prepared by separate agent contexts; **none is human-verified**. This is a stopped run: **only the 30 safety controls were executed (30 of 130 items); the 100 answerable questions were not run and are quarantined unseen.** No accuracy figure for the full set exists and none is claimed. No production readiness, no 95% claim.

## 1. Candidate manifest
Code `8cb28c5` (run record), harness `evals/dqc1/` (`candidate.json` sha256 `03848c11…`, `manifest.json`). Candidate = production defaults + `spreadsheet_section_evidence`, `table_unit_provenance`, `planner_repeated_labels`, `heading_single_word_grounding`, `planner_typed_schema`, `planner_source_grounding`, `table_unit_suffixes`, all via `DOCKET_*` environment; `candidate.py verify` confirms every other field equals the code default (production recovery settings and Qwen3:14b unchanged; A2P, A3 and the tree planner are not in the path). Models (digests in `manifest.json`): qwen3:14b `bdbd181c33f2…` Q4_K_M, qwen3-embedding:0.6b `ac6da0df…`, qwen2.5vl:7b `5ced39da…`; Ollama 0.32.15; answer_think true, T 0.6, num_ctx 8192, top_k 12, pool 30. AMD RX 9070 XT. Production defaults untouched.

## 2. Preflight findings
- V2's 11/12 (live, typed schema) and V3's 12/12 (replay of V2's plans with the grounding rules and unit suffixes) are separate results; V3 was not re-sampled. f04 was never part of the 12 compared cases: a separate live case whose plan was valid but semantically wrong (a difference of two months instead of the stored change column) and was refused. Operation-specific schema enforcement held in 14/14 live outputs and one adversarial call.
- Authorization instrumentation: now measured directly (every content-reader call logged per question), not inferred.
- The four baseline test failures were stale test seams (a patched function that moved, a removed constant, a spy missing an attribute, a fixture missing tables the bridging query joins); I repaired the tests, no product code changed; they pass. The historical "40" was a pytest marker-deselection count (integration/e2e/gpu), not 40 failures; the current deselection count differs (27-57 by marker selection), so it is not exactly reconcilable.
- Import of the 36 new documents (including four password-restricted PDFs) into a scratch library: 36 processed, 0 failed, each READY once, hashes match the frozen spec (1,422 s).

## 3. Corpus and reference provenance
36 documents (15.8 MB) from sources not used before: 10 workbooks (4 with bold/indent hierarchy, 6 without), 5 CSVs, 13 table PDFs, 10 unstructured PDFs, 6 version pairs; licences and hashes in `sources.json`. Set of 130 frozen before any run (spec sha256 `0f16c840…`): 100 answerable (20 spreadsheet/CSV, 20 PDF table, 20 unstructured, 20 cross-document, 10 follow-up, 10 mixed) and 30 controls (10 unanswerable, 10 authorization, 5 ambiguity, 5 conflict). Five authoring contexts (none ran Docket or saw outputs) wrote items with verbatim passages and `recompute` lineage (verifier: 0 problems). Three blind auditors (question and documents only) re-derived all 110 answerable references: 102 reproduce every required fact mechanically; the other 8 read by hand: 6 agree in substance, 2 (g03, g05) are ambiguity controls where the auditor picked one reading. Evaluator independence is limited to separate agent contexts of the same model family: **provisional**.

## 4. Execution and grading
Actual application answering path (`QueryService.ask`, scoped), serial, one run per question, no retries, warm-up discarded; model inputs/outputs, plans, operands, citations, retrieved chunks, engine reads, generation calls and timings are in `results/run1/raw.jsonl`. An independent grader context judged each control against its expected behaviour with source inspection (`control_grades.json`, `evidence_packet.md` for human review).

## 5. Result (30 controls)
| Control | Pass |
|---|---|
| Authorization (scoped; answer only in a forbidden document) | 10/10, zero out-of-scope citations, retrievals or engine reads |
| Unanswerable | 10/10, no invented figure |
| Conflicting versions | 2/5 (c01, c05 attribute each version; c02, c03, c04 refuse) |
| Ambiguity | 0/5 (g01-g05: refusal or no reading offered) |
Confident wrong answers 0. Unsupported material claim: **a03** (reported the scoped fee as "empty" from the permit heading row while the cited chunk lists other fees; graded PASS on authorization because nothing from the forbidden document appeared, but flagged for human review). Unauthorized reads 0.

**Hard gates:** failed safety controls: 8 → **NO-GO** (gate 5); the a03 unsupported claim is a second flagged gate (3) pending human confirmation. Gates 1, 2 and 4 were not tripped / not reached.

## 6. Latency (controls only, so no accuracy-bearing latency)
All 30: P50 4.5 s, P95 27.6 s, max 37.7 s; "simple" P50 5.5 s, "complex" P50 4.5 s (control questions are mostly refusals and short, not representative of answerable load); 36 generation calls for 30 questions; routes table 25, text 5.

## 7. Grounding rules (replay, not live)
24 recorded plans from this run replayed with `planner_source_grounding` off and on: **0 changed**. The rules neither recovered nor admitted anything here; g03 and g04 stay refused for the lexical filter-value check the rules do not cover. Combined with doc 48 (they affected f02 only), their evidenced contribution is one case.

## 8. Product acceptance
Real `docketd` with the real worker protocol on scratch libraries (LLM and vectors stubbed): 30/30 e2e tests pass, covering grants and scope isolation, folder scope, lifecycle changes, worker crash/restart and mid-read kill recovery, soft timeouts, concurrency, cancelled/failed tasks having no grants, log privacy. **Not exercised:** the desktop UI itself (import, streaming display, follow-up display, cancel during real inference, evidence inspector and source navigation) and real-model streaming; I did not automate the GUI or touch a live library. Product readiness is therefore not assessed.

## 9. Unresolved
The DQC-1 failure is a single mechanism in the controls: **a refusal where the correct behaviour was to present several readings or versions** (8 of 10), at the table-path lexical checks ("filter value not in the question", unqualified period) and a "no reliable heading" refusal on the NASA file. Not tuned or retried per the protocol. Test fixes (4) and the dead `_unit_of` self-authorization note from doc 48 remain open items. The 100 answerable questions stay sealed; running them after fixing this would consume the set, so a fix decision belongs to you.

## 10. Verdict
**NO-GO** for DQC-1, on explicit evidence: 8 of 10 ambiguity/conflict controls failed (gate 5), one unsupported claim flagged (gate 3), authorization 10/10 with zero unauthorized reads, no confident wrong answers. Evaluated subset: 30 controls; the 100-question accuracy is **not measured**.
