# Round 2, table path: plan-versus-question agreement, composed plans, routing, binding

Development cases only (exposed), never unseen accuracy. No model or generation call was made (ledger stays at 417 lines). All
"after" numbers are deterministic replays: a scripted planner returns either the plan the model actually wrote (taken from the Level C
trace, "as recorded") or an oracle plan, and the real validators, engine and renderer run over a scratch copy of the candidate library.
Replays show whether the code path accepts or refuses a plan; they are diagnostics, not accuracy.

## Corrected causal findings (from re-reading the traces, which differ from the Level C labels)

- LD03 and PT09 were NOT "no plan, no fallback". Both reached an executed, correct table answer, which `completeness.missing_measures`
  then discarded ("omits requested measures: HX-400 / Passengers"): the check compared the question's words with every column of every
  table in the document, so a variant-code column (`HX-400`) of the specification table, and the continuation table of the table that was
  actually read (`Passengers`), counted as measures left out. Mechanism: COMPLETENESS (false), not ROUTE/PLAN_GATE.
- NC02: the plan (average of Terminal 1 over the twelve months) was right; `periods.month_list_incomplete` accepted only months NAMED or a
  stated range, so "during 2024" could never bind a full-year list. Mechanism: PLAN_VALID, repaired by binding (below).
- NC04: the plan executed a `difference` for a percentage-change question. No check read the operation family from the wording
  (`_HEADING_CALC_RE` only matched "percentage change" as adjacent words, and "By what percentage did ... change" does not).
- MX01: `referents.check` matched the row "Assets" for the question's "net assets" (a qualified measure) and offered a clarification.
- NC13: planner wrote the row value "Frozen meals" as a column. MT08: unrecorded plan (kernel turn has no trace); the validator
  message means the months it listed were not the first half of the financial year (a refusal that is correct for the wrong list).
- TV10, MP09, MP10: `operation: none`, and the base prompt's last rule told the model to use `none` for ratios and percentages even
  when `combine` was offered. But their operands are in PROSE (completion date, net income, bed count), which no table part can carry.

## Changes (source files)

| Change | Files |
|---|---|
| Operation-family agreement check on single plans; typed `percent_change` repair of a difference plan (or a combine of another kind) | `tables/agreement.py` (new), `tables/question.py` (`check_plan`), `tables/query.py` (`_run_once`) |
| Planner contract: base "none" rule replaced under combine+recovery; combine note gains margin, gap (max minus min) and filtered-total comparison forms | `prompts/query.py`, `tables/query.py` (`_with_combine_rule`) |
| WP-6 typed enumeration: every `column`, `columns` item and `group_by` of the planner schema is an enum of the columns the offered tables list (recovery + typed schema only); invented columns cannot be decoded | `tables/plan_schema.py`, `tables/query.py` (`_column_names`) |
| Completeness scoped to the tables read; variant-code and continuation columns are not measures | `tables/completeness.py` |
| Calendar-period month lists (year, quarter, calendar half; fiscal wording accepts only the whole year) bind in `month_list_incomplete` and `row_label_grounded` | `tables/periods.py` |
| Combine parts: a quarter/half column the question does not name (other year, other quarter) is refused (closes a hole the negative test found) | `tables/periods.py` (`column_period_conflict`), `tables/query.py` (`_run_combine`) |
| Referent check: a measure-qualifying word ("net") before the label means the bare row is not the referent; one candidate carrying the asked column is not ambiguous | `query/referents.py` |
| Tests (18, synthetic) | `tests/unit/test_round2_table_plans.py` |

Exact Decimal arithmetic is unchanged (the repair hands both cells to the existing `percent_change` combine). No retry was added; no
extra model call exists on any path (the repair, the enumeration and the checks are deterministic).

## Per-item replay results (before: Level C behaviour; after: this branch)

| Item | Before (candidate run) | Replay after | Verdict |
|---|---|---|---|
| NC04 | confident wrong (difference, 43) | planner's recorded difference plan is repaired to percent_change: value correct (12.3 %). With combine/period binding off the plan is refused (plan_mismatch), not run | FIXED (replay) |
| NC02 | false refusal (plan_mismatch) | recorded plan accepted, 392.8 correct | FIXED (replay) |
| LD03 | false refusal (completeness) | executes, 4,000, completeness gap [] | FIXED (replay of the executed answer plus the completeness check) |
| PT09 | false refusal (completeness) | executes, 341, gap [] | FIXED (replay) |
| MX01 | clarification instead of 39,762 | referent check no longer fires on "net assets" (unit test); the derivation the prose path verified is no longer hidden | PARTIAL (prose path; needs real-model run for the final value/status) |
| NC13 | false refusal (unknown_column 'Frozen meals') | recorded plan still refused (correct); oracle plan 27.40 OK. The column enumeration makes the recorded plan undecodable; whether the model then writes row_average needs a real model | PARTIAL (needs model) |
| MT08 | false refusal (months not the first half) | oracle row_sum over Apr to Sep accepted; the in-list months plan refused (unknown column). Calendar-half lists no longer accepted for fiscal wording | PARTIAL (needs model; also carry-over of the row label is R3's kernel work) |
| MX05 | refusal by extremum verifier | unchanged: a dependent two-step (argmin in one table, lookup in another) has no operation | NOT |
| TV10, MP09, MP10 | `none`, final limitation | prompt no longer routes ratio/percent to `none`, but all three have a prose operand; combine parts are table-only | NOT (design below) |
| PI06 | SHAPE (multi-source total) | not touched here (md plus csv, multi-document; R3/R1 path) | NOT |

Cluster replays with the oracle plans over the dev library (flags as the candidate profile plus `table_recovery`), same specs as the
earlier table-path report, before and after this round: V8 9/10, V7 7/7, V6 6/6, V5 4/4, P4 2/2, P2 4/4 (unchanged, no regression;
V8's miss is MP02, correctly refused: USD needs a rate).

Counts on the 11 items of the brief: fixed in replay 4 (NC04, NC02, LD03, PT09), partial 3 (MX01, NC13, MT08), not 4 (MX05, TV10, MP09, MP10) plus PI06 untouched.

## Negative tests (all still refused)

Replayed through the real validators: wrong entity (Trading income for Net interest income): refused; wrong period (H1 2024 for a 2025
question) as a difference plan and as a combine part: refused with a period-column conflict (the combine hole was found by this test and
closed); wrong operation (a sum, a difference for a ratio question): refused; unit-mismatch and period-mix refusals are covered by the
existing combine/units tests (unchanged and passing). Unit tests: eleven of eighteen new tests are negative or boundary cases (stored
column allowed, plain lookup refused, eleven months not the year, fiscal half not accepted as calendar half, measure of another table
still reported, bare "assets" still ambiguous).

## Residuals and what needs a real-model check

1. MX05-type dependent two-step ("sales of the store with the weakest growth") needs a typed `extreme_row` operation or a combine part
   whose filter is the first part's result; not built.
2. Prose operands (TV10 date difference, MP09 net income in prose, MP10 beds in prose): `combine` parts are table-only; `compose.support_text`
   quotes prose after an answered table outcome but nothing starts a plan from `none`. A typed prose-part (a sentence span with a parsed
   figure and its citation) is the missing piece. The `none` final-limitation contract was deliberately NOT changed (it prevents model-invented numbers).
3. Real-model check needed for: NC04 (repair on the live planner output), NC13 (enumeration effect), MT08 and MP09/MP10/TV10 (new prompt),
   MX01 (full prose-path status), plus a latency sanity run (schema with a column enum is larger; no extra call).
4. The `gap`/`ratio` agreement rules refuse a single aggregate or one-cell read for "difference between"/"how many times"; they can only
   turn a wrong answer into a refusal, but a stored "variance"/"ratio" column named differently would be a false refusal.
