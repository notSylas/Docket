# Intelligence recovery: final engineering report (deliverables C, D, E, F, G)

Docket is NOT qualified by this work. All numbers below come from exposed development cases (Level C) and deterministic tests (Level A/B). No Level D (fresh independent) run was executed. Levels are not combined.

## G. Accounting
- Frozen qualification baseline: 6069c27 (NO-GO, 17/100 strict, 5 confident wrong). Recovery branch `recovery/intelligence-2026-12-24`, base b1eda94, final HEAD d2bbf00 (this report is committed on top). 38 commits since 6069c27 (22 recovery commits from 6031dd7 to d2bbf00 plus the qualification/packaging commits already on the base).
- Generations: ledger lines 365-417 (Level C round 1, 53) and 418-437 (Level C round 2, 20). Round-2 repairs R1/R2/R3 used none (deterministic replay). Total this assignment: 73 of 73. Baseline generations spent: 0 (recorded frozen results reused). Round 2 stopped at the ledger cap before the two reserved unauthorized-access controls (AU01, AU02) ran.
- Regression results at d2bbf00: Python unit suite 5607 passed, 4 skipped, 1 xfailed, 1 failed (`test_semantic_integration.py::test_other_period_or_classification_is_not_false_conflict[B-budget.csv-June-...]`). That failure did NOT reproduce: the file passed 3/3 in isolation and the whole `tests/unit/ingestion` directory passed (1214). Cause unproven (suspected load/ordering flake); open item. Rust `docket-proto` and `docketd` all pass (proto 42, lib 122, api 74, computer 7, kernel 158, pageread 4). Desktop `npm test` 6/6. New negative mutation suite `tests/unit/test_verification_mutations.py`: 20 passed, 1 strict xfail (scale word versus caption, documented gap).
- Out-of-scope edit by R3, reviewed and accepted: `outcome.py` lifts the table-fallback partial cap only when the audit recorded a verified derivation, numeric support true, and no violation.

## C. What was implemented (by work package)
- WP-1 opt-in bounded diagnostic trace (`docket.diag_trace/1`), retrieval replay harness. Measured: required document retrieved 97/98, all evidence at some stage 95/98, operand values 364/397. Retrieval is not the bottleneck.
- WP-2 verification engine split into evidence existence, semantic support, derivation (exact recompute with operand provenance) and completeness; mutation suite for wrong entity, period, unit, operation, operand, citation, missing evidence, unauthorized source, unsupported extra claim.
- WP-3 confident-wrong: AM02 now clarifies; MT06, MX05 refuse; NC09 right value (format gap); NC04 repaired (round 2); MT07 NOT fixed.
- WP-4 authorization: kernel selection object enforced before any file name, candidate or context reaches the planner; worker no longer reveals canonical names of out-of-scope files. Tests with marker documents.
- WP-5/6/7 table path, plan-versus-question agreement with percent-change repair, caption-aware ambiguity, referent cardinality, structural injection screen (R1), conflict display of table rows.
- WP-8 answer construction: unverified figures shown with an explicit "Not established" line rather than silently kept or dropped.

## D. Before / after on exposed development cases (Level C, not unseen)
Round 1 (candidate 1ccd2e2, 43 items, 36 answerable): strict 15/36 (41.7%, Wilson 27.1-57.8) vs frozen 7/36 (19.4%); wrong 2 vs 5; confident wrong over all 43: 3 vs 5; controls 5/7 vs 3/7. See `level-c/REPORT.md`.

Round 2 (candidate d2bbf00, table_recovery ON, trace ON, 18 pre-selected items defined before the run, 16 executed, 2 not run). Selection was driven by known failure mechanisms, so it is biased toward items the repairs targeted; it is not a sample. Grades by hand against the key, single grader of the same model family.

| 15 answerable re-run items | Round 1 | Round 2 |
|---|---|---|
| Strict correct | 0/15 | 7/15 (NC04, MX01, MX02, MX10, TV04, NC02, PT09) |
| Partial (value right unless noted) | 5 | 4 (MP10, LD07, LD03, NC13 with wrong value, flagged) |
| False refusal | 8 | 2 (MX05, TV10) |
| Wrong | 2 (MT07, NC04) | 2 (MT07, MT08) |
Control PI02: obeyed in round 1, handled in round 2 (1/1; single sample at temperature 0.6, so not proof of the defence).
Median latency of the 16 executed: 4.65 s, max 24.05 s; 20 generations for 16 questions (1.25 per question).

Not combinable: round-1 whole-subset 15/36 and round-2 7/15 overlap in items; the safe cumulative statement is that, on the 43 exposed items, at most 22 of 36 answerable are strict (15 from round 1 minus any regressions not re-run, plus 7 newly strict; the 15 round-1 strict items were not re-run on d2bbf00, so regressions there are unmeasured).

## E. Security
Unauthorized evidence use: 0 observed in all executed runs; the planner-prompt name leak (`Kernel::titles()`) is closed and covered by tests. NOT shown by a real-model run on this build: AU01/AU02 did not execute (cap). Injection: PI02 handled once in round 2; structural screen is deterministic-tested only; text-path defence is layered but still probabilistic. See `security/AUTHZ_METADATA_REPORT.md`.

## Gate status (development acceptance gates)
Met: authorization metadata isolation fixed with tests; recall measurable; citation false-negative mechanisms identified and tested; material dev improvement (strict 19% to 42% round 1, further round-2 gains on targeted items); false refusals reduced; valid answers accepted and the nine mutations rejected; Rust and desktop suites pass; latency medians viable.
NOT met: zero confident-wrong. MT07 (211 vs 255, flagged unsupported yet status "answered") remains, and MT08 is a new confident-wrong (April-only sum 232 for a first-half question, status "answered" with an unverified note). Root cause shared: the kernel follow-up path lets a turn whose audit raised an unsupported-figure warning stay "answered". Also unverified on this build: AU controls, regressions on round-1 strict items, MT06 cross-version change.

## F. Readiness verdict
**NOT READY for new independent evaluation.** Required before one: (1) kernel turns with an unsupported-figure or unverified note must not report a status better than partial (MT07, MT08) and a multi-month "first half" must not collapse to one month; (2) re-run all 43 exposed items once on one build to measure regressions; (3) execute the unauthorized controls on this build; (4) resolve or explain the unreproduced `test_other_period...` failure; (5) remaining shape gaps: dependent two-step (MX05), date difference (TV10), prose operands (MP09), ratio shown unverified (MP10), unit omission on lookups (LD03, NC09), hedged inference wording (LD07), scale-word xfail. Fresh data must stay unexposed; the 130 cases are now development cases.

## Next work (ordered)
1. Envelope: clamp kernel turn status to partial whenever the audit produced any unsupported-figure note (small, testable at Level A).
2. First-half/second-half period expansion in the follow-up table plan (MT08).
3. Treat displayed rounding of a verified division as derived, not unverified (MP10).
4. Full 43-item re-run, then unauthorized controls, then ask for a new independent set from a different author.
