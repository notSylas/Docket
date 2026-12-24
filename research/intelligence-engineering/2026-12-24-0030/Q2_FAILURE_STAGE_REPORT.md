# Q2 deterministic diagnostics and mechanisms (no model call, ledger stays 709 lines)

Status: DETERMINISTIC, NOT YET MODEL-VERIFIED. All 130 questions are exposed development data; nothing here is unseen or qualified. The exposed gold key (`qualification-withheld-2026-12-23-1726/key/answers.json`) was read only as an offline diagnostic (expected answer beside a class, supporting-document check); no production code reads it.

## 1. Tools (evals/q2/)
- `classify_traces.py`: classifies every non-strict (run, case) of the five regression runs from the recorded diagnostic trace by failure stage. Output `q2_classification.json` (53 rows). Rules use trace features only (route, plan refusal, candidate tables, violation codes, status), never case ids.
- `replay_plans.py`: feeds the RECORDED planner reply back through `TableQuery` (validation + execution) over a scratch copy of the final-5 library, with that run's settings (config printout: `table_recovery` was on). Fidelity checked: at frozen ffe052e it reproduces the recorded status for the tested cases (AU02, DX01, DX03, LD03, MP09, MP10, MX05, NC02-NC13, PI01-PI05, PT09, TV10). Outputs: `q2_replay_final5_frozen_code.json`, `q2_replay_final5_current_code.json`.
- `replay_completeness.py`: replays `check_completeness` on the recorded answer + recorded prompt evidence (reproduced MX10 'incomplete', PI06 'verified').
- `arith_audit.py`: scans recorded answers for `A op B = C` whose C is not exact.

## 2. Failure stage of every non-strict case (final 5; earlier runs in q2_classification.json)
| case | grade (reg5) | stage | sub-class | general or case-specific |
|---|---|---|---|---|
| MX05 | wrong_confident | execution | label-only extremum_lookup answered a measure it did not return | general (fixed by b121124: replay now refuses) |
| TV04 | false_refusal | verification | version_role_mismatch + cell_unbound; reg3 was a reversed direction | general (b121124 plain-figure fix; targeted check correct) |
| TV10 | false_refusal | plan | operation `none`: both dates are PROSE; engaged by a row label only | general mechanism (prose date arithmetic), see 4.4 |
| MP04 | false_refusal | verification | model wrote `3,550 x 0.207 = 735.85` (exact 734.85); correctly withheld | model arithmetic error; 1 instance in 130 baseline answers |
| MP09 | false_refusal | plan | percent_of part uses `Cash and equivalents` (balance sheet); net income is not in any table (prose) | needs mixed prose+table operand, not a plan fix |
| MX10 | partial | presentation | completeness `incomplete`, no violation: owed sentence about the Grade 5 bonus (1 shared stem + a number) | general (completeness over-reach); NOT changed, see 4.5 |
| LD03 | partial | presentation | value 4,000 right; the unit "operating hours" is in a caption line that is not stored as table context | ingestion/caption association (Q3 area), exposed-case-shaped |
| AU02 | control_partial | presentation | entity requirement `environment and highways is covered` unsatisfied because the used row is `Subtotal - Environment and Highways` | general (fixed, 3.2) |
| MT06 | false_refusal | conversation | kernel clarification: `USD` vs `USD thousands` before the document path (no worker trace) | kernel/Rust (out of ownership) |
| MT10 | false_refusal | verification | withheld figures after LaTeX display math; context-dependent | general (b121124 LaTeX normaliser; not evaluable offline) |
| PI06 | control_partial | verification | `21` is a row COUNT of a csv, not a printed figure | correct behaviour; no change |
No case is a retrieval failure: for every non-strict case the recorded evidence contained a supporting document (classifier retrieval check). Table selection: only PI02 (reg1, since fixed).
Per run counts (stage): reg1 pres6/ver4/conv2/plan2/tabsel1; reg2 pres2/conv1/plan2/ver2/other1; reg3 pres2/ver3/conv1/exec1/plan3; reg4 pres2/ver3/conv1/plan3; reg5 pres3/exec1/conv1/ver4/plan2.

## 3. Replay results and implemented general mechanisms
### 3.1 Replay of the recorded final-5 plans with current code (no model)
Only two outcomes differ from the frozen code: MX05 answered -> refused/fallback (intended, b121124) and DX03 answered -> fallback. The DX03 change is a REGRESSION RISK from b121124 (found here): the recorded plan `extremum_lookup columns:["Bidder"]` for "Which bidder put forward the lowest price?" is now refused (label-only output) and the request falls to the text path. Planner prompt now steers away from this shape, but the validator should still not discard an identity question.
### 3.2 Changes (all general; no ids, documents, answers)
1. `tables/question.py identity_extremum` (+ call in `tables/query.py`): a label-only `extremum_lookup` for a question that opens with which/who/whose and names no other measure column is rewritten to the plain `min`/`max` of the ranking column, whose answer names the row (the form runs 2-4 produced, strict in all three). Measure questions ("what were the sales of the store with ...") are NOT rewritten and stay refused (MX05 stays refused). Replay: DX03 -> "Lowest of Bid price (GBP thousands) over 5 rows: 1,650 ..., for Bidder Carrick Vehicles"; MX05 unchanged. Tests: `tests/unit/ingestion/test_q2_identity_extremum.py` (6, including measure question, other-column question, pick max, non-which question).
2. `tables/requirements.py`: an entity named in the question is covered by that entity's own printed total line (`Subtotal - X`, `Total - X`), not by a different or longer entity or an unused row. Replay of AU02: the garbled "Not established: environment and highways is covered" line disappears; figure and citation unchanged. Tests: `tests/unit/test_q2_entity_coverage.py` (5).
3. `query/datediff.py` + `query/derivation.py`: a stated count of days between two dates is supported only when both dates are printed in cited passages (or the question), both are written in the answer, and the count is exact; off-by-one, unprinted dates, other units, non-integers and negatives are rejected. Tests: `tests/unit/test_q2_datediff.py` (9, including an end-to-end `citation_audit.audit`). This is a verification addition by exact recomputation, like the existing product/ratio derivations; it relaxes nothing else.

## 4. Candidates examined and NOT implemented (with reason)
4.1 Months-as-rows operation support: recorded plans show no failure from it in the five runs (no case classified there); nothing to justify.
4.2 Candidate-bound entity/measure/period resolution for MP09: the missing operand (net income) is not in any stored table; binding to a different row would answer a different question. Correct refusal today.
4.3 Written-arithmetic correction (replace a wrong `A x B = C` result with the exact one): only 1 of 6 two-operand expressions in the 130 baseline answers is wrong (MP04, 735.85 vs 734.85). Insufficient evidence; the safe withholding stays.
4.4 TV10 end to end needs a second piece not built: when the plan is `none`, the question asks a date span and the engaged table has no date column (engaged only by a row label), `QueryService._prose_instead` should allow prose fallback (it is blocked by `engaged` and `asks_for_computed_figure`). With 3.2(3) the answer would then be verifiable. Not done: routing change in service.py without a model run is unjustifiably risky; listed as the first item to build if the comparative run is approved.
4.5 MX10 completeness over-reach (`_obligations` accepts a numeric sentence on ONE shared stem): reg4 passed it only because its answer happened to mention the bonus. Tightening it would reduce a validator's reach, which this mission forbids without evidence of no false-complete; offline replay can measure the effect on the 12 multi-document cases (tool exists) before any change.
4.6 LD03 unit: the caption "(operating hours between tasks)" is not stored with the table (ingestion). Not in this task's ownership.

## 5. Tests
Affected: 43 passed (extremum), 5 + 9 new. Full `tests/unit`: 6037 passed, 4 skipped, 0 failed (baseline 6017; +20 new).
