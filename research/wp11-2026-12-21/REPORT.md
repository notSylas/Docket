# WP-11 — model / planner / validator / execution isolation diagnostic (2026-12-21)

Cases: the 13 shared failures (a018 a019 a038 a049 a053 a058 a059 a072 a073 a075 a078 a085 a097). They are **exposed development
cases, now contaminated for qualification**; nothing here is independent accuracy evidence. Library: scratch copy of the independent
evaluation's candidate library (never the live library). Flags: the candidate set (period_binding, planner_typed_schema, table_combine).
No production code was changed. Generations: 11 for WP-11 (10 planner/answer captures, 1 prose answer), ledger lines 7-17 of
`research/ledgers/docket-generations.jsonl`; combined with Activity 1 (6) = 17 of 22. Stages B and D used zero generations
(a gate raised on any generate call).

Method: Stage A recomputed expected values from stored cells (`results/stage_a.json`). Stage B replaced only the planner call with a
hand-written correct plan and ran the real validator, engine and renderer. Stage C captured the real model plan (one call per case,
`results/stage_c.json`). Stage D mutated the one accepted oracle plan and probed with question wording that removes a single blocker.
Stage E re-ran a053 with the table path removed to test answer generation from correct prose evidence.

## Matrix

| id | expected | stored evidence | model plan (Stage C) | oracle plan result (Stage B) | first causal failure | contributing | confidence |
|---|---|---|---|---|---|---|---|
| a018 | 3714 MWh | row present in table | none: never planned; routed to text | n/a | **routing**: no operation word, so the table route is not taken (`query/unified.py:44-48,281-289`) | text retrieval returns 12 chunks that read only "Dunmore Flats" (cell chunks hold no value); model correctly says unknown | high |
| a019 | Kestrel Ridge 25.3 | present; Period stored as `2025-08` text | correct (max, Period eq 2025-08) | refused `plan_mismatch` "2025-08 not in the question"; with the value in the question: answered 25.3 Kestrel Ridge, cited | **validation**: month words not bound to stored ISO text (`tables/query.py:560,595`, `question.py:684`) | none | high |
| a038 | 33579 | present | correct (sum, Site eq, Period in 12 months) | refused, same reason | **validation**: same | none | high |
| a049 | 1,555,050 | present | wrong: `combine sum` of the 2024 and 2023 files | refused `ambiguous_table` (2023 file rival); named file: answered 1,555,050 | **planning** (model combined across files for "Q1 plus Q2"; validator correctly refused it) | validator also refuses the correct plan: file-name year is used only when the file states a Jan-Dec span and a period value is selected (`tables/periods.py:95-102`) | high |
| a053 | 90 days (non-renewal) / 60 days (termination) | both clauses in prose chunks, ranked 1-2 | `none` | no table plan applies | **routing/fallback**: table path owns the question, its limitation replaces the prose answer because the contract says `engaged: true` (`query/service.py:1144`) | none; with the table path removed the model answered correctly with both citations (Stage E) | high |
| a058 | 10,496,500 | present | correct (sum Revenue, no filter) | refused `ambiguous_table`; named file: answered 10,496,500 | **validation**: the question says "2024" but filterless whole-file sums get no year from the file name (`periods.py:102`, `question.py:853`) | none | high |
| a059 | 5.94% | both files present | correct (percent_change of two sums) | refused "which figure comes first in time is not established" | **validation**: `percent_change` orders figures only from a single selected period filter (`tables/query.py:640-646`, `periods.period_key`); the year exists only in the file name | none | high |
| a072 | -12.98% | present | not captured (same refusal as the screening run) | refused, same | **validation**: the plan filters Year as a value but the same ordering rule applies | none observed | medium |
| a073 | 2025-07 (13599) | present | wrong: sums the year, not the month with the maximum | no plan in the vocabulary | **vocabulary gap**: no group-by/argmax | the 12 month literals also fail grounding | high |
| a075 | -360 | Total row stored as an ordinary row | wrong: filters column `Full year` (a column that does not hold `All wards`) | **accepted, -360, cited** | **entity/measure binding** (model chose the wrong filter column) | none | high |
| a078 | 284.5 million yen | PDF table with generic headers; header in first data row; unit only in chunk text | wrong: four `eq` filters ANDed on `Column 1`, one column | no plan in the vocabulary (sum across columns and rows) | **representation + planning**: generic PDF headers, no unit in the table, no cross-column total | validator refused on grounding | medium |
| a085 | 37.3 | docx table stored | correct (sum with Region in two values) | validated, then refused: file type not supported (`tables/engine.py:421`) | **execution**: calculations over docx tables not supported | none | high |
| a097 | 67,300 | table plus an update in prose | wrong: lookup of the printed Total (59,300) | no plan in the vocabulary (table plus prose update) | **vocabulary gap** (mixed table and prose) | docx execution refused as for a085 | medium |

Answer synthesis: every table answer is built by code from the result with citations; no generation. The only generated answer
(a053, Stage E) was correct and cited. Citation support was present on all accepted answers.

## Validator discrimination (Stage D, `results/stage_d.json`)

Of 9 oracle plans, 1 was accepted (a075). 7 correct plans were refused by the validator or engine (a019, a038, a049, a058, a059, a072, a085).
With one blocker removed from the question wording, three of those executed correctly (25.3 Kestrel Ridge; 1,555,050; 10,496,500).
Controlled mutations of the accepted a075 plan: 7 of 8 were refused (wrong measure, wrong row, dropped filter, wrong combine kind,
unrelated column, wrong sheet, same column twice). **1 of 8 was accepted wrongly: replacing sum by average gave -60 for a "total"
question** (the validator does not compare the aggregation with the question's word). The refusals are mostly lexical grounding
(plan literal must appear in the question), which also explains the 7 false refusals. Discrimination is therefore real but comes
from the same mechanism that blocks correct plans.

## Model versus architecture

Model-plan errors: a049, a073, a075, a078, a097 (5 of 13). Correct model plan refused or unexecutable: a019, a038, a058, a059, a085 (5), plus a072 likely.
Never reached a table plan or refused a prose answer: a018, a053 (2). So most of the 13 are architecture failures, not capability.
Even a perfect planner would still fail a073, a078, a097 (vocabulary) and a085 (docx).

## Ranking of the ten interventions

1. **Typed intermediate representation / period binding (4, with 7)**: justified, 5-6 cases (a019, a038, a049, a058, a059, a072). Carry a resolved period (year, month, quarter) from the question into the plan and match it to the stored period or file-name year, replacing the "literal must appear in the question" test for temporal values. Lowest risk, general.
2. **Routing/fallback (3)**: justified, a018, a053. Table-intent regex is lexical; a "table limitation with prose support" should fall back. Small, general.
3. **Deterministic execution (7)**: justified, a085 (docx tables), maybe a097. Medium effort.
4. **Plan vocabulary / typed IR (4)**: a073, a078, a097 need argmax-by-group, cross-column totals, table plus prose update. Larger; only after 1-3.
5. **Document representation (1)**: a078 (generic PDF headers, units outside the table), a018 (value-less cell chunks). Real but narrower.
6. **Validation discrimination (6)**: one demonstrated gap (aggregation word vs operation). Add with 1, not alone.
7. **Entity/measure binding (5)**: a075 and a078 only, model-visible schema (2) may help; small evidence.
8-10. Retrieval completeness (8), model capability (9), answer synthesis (10): no case where these were the first cause. Not justified.

## Smallest coherent work package

**Temporal binding and routing fallback**: (a) resolve question periods to normalized values and accept a plan filter equal to a resolved value, (b) use the file-name or sheet year when a filterless whole-file operation is unambiguous, (c) order `percent_change` parts by that year, (d) let the table-intent route fire for "how much" questions and let a limitation with strong prose support fall back. Expected to unblock a018, a019, a038, a049(plan permitting), a053, a058, a059, a072 without benchmark-specific logic; a085 needs separate docx table execution. All behind existing flags, to be qualified on a new unseen set.

## Unresolved

a072: the real model plan was not captured (identical refusal to a059 in the screening run, so inferred, not observed). a078 and a097: partial causes only, the ordering of causes is uncertain.
