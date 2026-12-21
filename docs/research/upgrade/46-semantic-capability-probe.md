# 46 - Semantic capability probe (planner vs A2P vs compositional program)

HEAD at start `e4c973a`; probe code and results `fb767f8` (`evals/semprobe/`). Flags untouched. Scratch library only (`work2`, 9 documents). AI-prepared evidence, one sample per question at temperature 0: **8 live questions are anecdote, not a rate.** No production readiness, no 95% claim.

## Corrections found while inspecting the 23 exposed questions

- **f22's frozen reference was wrong** (467415). `build_fresh.py` keyed a dict by year and the "Year to Date" 2024 row overwrote the annual 2024 row. Correct value: 964957 - 652156 = **312801**. The frozen file is untouched; `oracle_fresh.json` carries `reference_corrected`. No DIR-02 result changes (every variant refused f22).
- **No oracle needed a new operation.** All 23 programs are expressible in the existing closed plan language and **21 execute** (f18, f19 refuse on blank cells). f05, f06, f08-with-qualifier cases need rows bound by row id because the budget's `Revenue` / `Expenditure` section rows are not stored as sections, so "Grants" appears twice with no parent.

## Experiment

Same evidence for both LLM arms: the existing planner's table description (`describe`) of the one scoped table, read through `records(allowed)`. Existing planner = `TableQuery.run` unchanged (1 call). Compositional arm = one call, schema-constrained JSON, a flat DAG of typed nodes (`cell`, `rows`, `aggregate`, `extreme_entity`, `difference`, `compare`, `ratio`, `percent_change`, plus an `unresolved` list). `extreme_entity(argmax, entity, measure)` is distinct from `aggregate(average, measure)` in the canonical form (tested, zero calls). Qwen3:14b, think off, no gold, no oracle, no A2P output shown. **16 of 16 calls used**, no retries. Semantic correctness = structural equality of the program with the oracle program (row values match on last path segment; f05 and f22 additionally require the section qualifier the question names), judged before and independent of the number.

**Difference from the rejected intent-first prototype (doc 42):** that prototype made one typed call that chose documents, a mode, "needs" and a `simple` flag, then ran the unchanged planner. This probe changes the *program* the model writes (operand roles, nesting, comparison direction, unresolved list), not the routing, and does no document selection. It is a different experiment, not a repeat; it shares only "one model call, then the existing engine".

## Case-level result (8 diagnostic cases)

S = semantic program correct; N = number correct. "Safe" = refused or fell back with no wrong figure.

| Case (focus) | Oracle: expressible / executes | Existing planner | A2P (no model) | Compositional program |
|---|---|---|---|---|
| f02 operation scope: longest (max) vs measure name "avg_stay" | yes / yes (8.0) | S no: `max` right, filters put in a `left` slot, invalid plan, safe fallback. **Mechanism: plan serialisation** | S no: average of the column, **confident wrong 5.475**. **Mechanism: lexical operation/measure collision** | S no: `argmax` returning the month (wrong answer role); not executable, no answer. **Mechanism: answer role (compositional NL)**; it did not compute an average |
| f03 nested filter + count (>100) | yes / yes (7) | **S yes, N yes (7)** | S yes for the best program, but tied with another: safe refusal. **Mechanism: ranking tie** | S no: threshold dropped, count of all Northgate rows (12). Unguarded this is confident wrong; the existing plan check refuses it. **Mechanism: unconsumed constraint** |
| f05 schema binding: section-qualified repeated label | yes with row-id binding / yes (345) | S no (section missing), ambiguous_row safe refusal | S no, ambiguous safe refusal | S no (disconnected node, "Grants" only), ambiguous_row safe refusal; `unresolved` left empty. **Mechanism: knowledge representation** (section not stored, duplicate labels collapsed in the model's view) in all three |
| f08 comparison + fiscal period | yes / yes (258) | S no: direction reversed (FY2021 - FY2024); guard refused, safe. **Mechanism: comparison direction** | S no: count of two rows, **confident wrong 2**. **Mechanism: no cross-column difference program** | **S yes, N yes (258)** |
| f09 sum of two named rows + fiscal period | yes / yes (6986) | S no: sum written with `left`/`right` sides, invalid plan, safe fallback. **Mechanism: plan serialisation** | S no: average, below floor, refusal. **Mechanism: operation vocabulary / floor** | Strict S no: field named `measure` where `column` is required (malformed); with that one alias S yes. Not executed in the run. **Mechanism: output-schema slip** |
| f10 orientation (months as rows, station as column) | yes / yes (128) | **S yes, N yes** | S no, refusal. **Mechanism: lexical linking (entity is a header)** | **S yes, N yes** |
| f20 row-to-row comparison ("how many more") | yes / yes (7823022) | **S yes, N yes** | S no: average, below floor, refusal. **Mechanism: operation vocabulary** | **S yes, N yes** |
| f22 comparison + period under a section | yes / yes (312801, corrected) | S yes, but guard `plan_mismatch` ("Annual Totals" not in the question): **false refusal by a restrictive safeguard** | no candidate program (period unbound), refusal. **Mechanism: period binding** | **S yes, N yes (312801)**; the same guard would also refuse it |

Totals on the 8: oracle 8/8 expressible, 8/8 executable. Existing planner S 4/8, N 3/8, confident wrong 0. A2P best-program S 1/8, N 0/8, **confident wrong 2** (f02, f08). Compositional program S 4/8 strict (5/8 with the one field alias), N 4/8 where executed, no confident wrong in the run, **1 latent confident wrong without the existing plan check (f03)**, `unresolved` used 0/8 times (including f05, where it was the correct output). Latency per call: planner median 1.9 s, program 3.3 s (max 5.2 s).

## Answer to the investigation question

On this evidence the dominant limits are, in order:

1. **Knowledge representation and binding** (f05, f10 for A2P, unit attachment below). It is the only failure all three arms share, and no model or ranker can bind a row whose section is not stored.
2. **Compositional language understanding in the candidate ranker**: A2P gets 1/8 programs right where the same model reading the same table gets 4/8. Its lexical construction cannot assign roles (answer role, direction, which column is the measure).
3. **Execution restrictions**: two answerable questions are refused on blank cells (f18, f19), and the plan check refused a correct plan (f22) because the section label is not in the question. These are conservative on purpose but each is an accuracy failure.
4. **Operation expressibility** is not a limiter on this set (23/23). **Evidence availability** is mostly sufficient (units below).

**The neural compositional representation did not show an advantage.** It matched the existing planner's 4/8 (different cases: it won f08 and, with an alias, f09; it lost f03) and added three failure modes the closed plan does not have: a dropped constraint (f03), a wrong answer role (f02), and a malformed field (f09). It never used `unresolved`. I added no heuristic layer and no extra call.

## Units (do not invent)

Of the 23, 15 have a unit stated in the source (column-name suffix, caption or title row): f02 days, f04 percent, f05-f09 thousands of dollars, f10-f13 mm, f18 g, f19 mm, f22-f23 thousand MWh. The other 8 state none (counts, scores, census persons, planets): leave unknown. The engine recovered the stated unit in 4 of the 15 executed or refused cases (f02, f22 and, misread, f08 and f09 as `USD thousands in`: "(in thousands of dollars)" is parsed with "in" as inches). It returned no unit for single-cell lookups (f04-f07, f10, f11, f23), and none for the rainfall sum f12 although the title row says `(mm)`. So units are **recoverable from the original sources without invention for 15/23**; the loss happens between the stored header band and the operand.

## Strongest remaining hypothesis

Failures concentrate where the model or ranker is shown a table whose hierarchy, repeated labels and units are not in the structured view (f05 in every arm, f12 and f22 units/period). **H1:** ingesting row sections for spreadsheets generally (an unlabelled one-cell row followed by rows and a total is structurally a section), listing repeated labels with their parents in the model's view, and carrying the header-band unit to every operand will remove more errors than any change of planner. It can be tested with zero model calls on the 23 oracles by checking that every oracle program becomes name-expressible and unit-annotated, then re-running one planner pass on a new unexposed set. Second, weaker hypothesis **H2:** the planner's compositional errors (slot confusion, direction, dropped threshold) are checkable by consuming every constraint of the question in the program; whether that needs a model is open and was not tested.

Not done: no new questions, no fresh qualification set, no second sample, no change to production code or flags.
