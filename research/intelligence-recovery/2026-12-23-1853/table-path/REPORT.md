# Table path repair (WP-5/6/7): report

Scope: clusters V8, V7, V6, V5, P2, P3, P4, P5, U1, D1, D2 of VERIFIED_TAXONOMY.md. No model or generation call was made (ledger unchanged
at 364 lines). All replays use a scripted planner that returns an ORACLE plan (the plan a correct planner would write) and the real
validators, engine and renderer over a scratch copy of the exposed dev library. They show whether the validation/execution path
can accept a correct plan. They are diagnostics, NOT accuracy, and the dev cases are exposed, never "unseen".

## Replay counts (valid answer given an oracle plan; denominator = dev items in cluster with an oracle plan)

| Cluster | Frozen 6069c27 | Branch HEAD before this work | After (flags as frozen config) | After + table_recovery |
|---|---|---|---|---|
| V8 plan_mismatch (10) | 0/10 | not separately measured | 1/10 | 9/10 (MP02 correctly refused: USD needs a rate; NC08 value right, scale 159,611 vs 159.6M) |
| V7 ambiguous_table (7) | 0/7 | - | 7/7 | 7/7 |
| V6 named-row guard false fire (9 items) | 9/9 fired | - | 0/9 fire (2 are prose/conflict items, guard-only check) | same |
| V5 page cross-check (4 oracle specs of 6) | 3 "not verified", 1 refused | - | 3/4 | 4/4 |
| V5 page-cell disagreement, stored PDF rows | 324/524 | 44/524 | 0/524 | 0/524 |
| P4 section header vs subtotal (2) | 0/2 | - | 0/2 | 2/2 |
| P2 composed ops (4 of 6 with oracle plans) | 0-1/4 | - | 1/4 | 4/4 |
| P3 prose fact on table path (3) | final limitation 3/3 | - | falls back to prose path 3/3 (answer quality unmeasured) | same |
| P5 period binding (2) | 0/2 | - | 1/2 (PT08) | 1/2 |
| U1 unit scope (NC09) | wrong unit "GBP thousands" on a score | - | fixed (value 79.8, no unit) | same |
| D2 printed total (NC15) | refused | - | refused | 1/1 (total set aside, stated in answer) |

Not fixed: TV10 (date difference from prose), MX08 (dependent two-step across documents), MX06 (two-step plan with an invalid planner
filter), D1/NC07 (parser header swallowed the first data row: stored structure, needs re-ingest or a parser change), P1, PT09.

## Mechanisms repaired (source)

- V6: `query/table_rows.py` period labels (FY2023, H1 2024) and heading-like rows no longer name a row; `outcome.classify` marks a guard
  answer (`is_guard_answer`) INSUFFICIENT_EVIDENCE, never complete.
- V7: `tables/relevance.py` (caption/heading stems, `discriminates`), `question.check_only_table` ignores a rival the question
  discriminates against by caption; `engine.table_context` includes the table's own caption lines.
- V8: `bindings.py` numeric bands, aggregate-row names, parenthetical names, initialisms; `question.py` measure-word "average" accepted
  only where the source prints it (a plain "average revenue" lookup is still refused); numbers consumed by band bindings count as used.
- V5: `integrity.py` reconciles stray edge punctuation, parser-clipped boxes (widened re-read must equal the stored text exactly) and
  dash spelling; a changed digit or word still disagrees.
- D2/P2: `totals.py` (printed totals by label or exact arithmetic, set aside with a note; refusal kept in `check_result`), part-of-whole
  proof for percent_of, `periods.column_period_key` for percent_change across period columns, `rounding.py` (shown figure only; exact value kept).
- P4: `labels.py` (section header to its closing subtotal row only when it has no figures; unique distinctive partial label; month-year to stored month label).
- P3: `contract.engages` discounts document-identity words (recovery only).
- P5: `periods.caption_years` (numbered caption year).
- U1: `units.py` clause-qualified money statement ("prices in GBP thousands") applies only to columns naming that subject; `_period_labelled` stops "Month ... / Apr" being read as a unit.
- A bug found by the unit suite and fixed: arithmetic printed-total detection accepted a half-unit slack per row on whole-number columns (called 7 the total of 5, 3, 0); whole-number columns now need exact equality.

## Flags

No default flag was changed. Evidence: of the existing flags, only `table_recovery` changes any outcome on the dev replays (V8 1 to 9 of 10,
P4 0 to 2, P2 1 to 4, V5 3 to 4, D2 0 to 1); `planner_source_grounding`, `table_alternatives`, `planner_repeated_labels` add 0 on every
cluster (replay with all four equals recovery alone). They stay off. `table_recovery` is recommended for the next candidate profile, but a
default change was not made here because the confident-wrong controls replay for the whole library (not just oracle plans) was not run
without a model; the negative tests below cover the new rules only. The V7, V6, V5, U1 and the totals-refusal fixes are flag independent.

## Negative tests (tests/unit/test_table_path_recovery.py, 31 tests)

Plain "average revenue" lookup still refused; averaging cues never become measure words; non-total rows not excluded; whole numbers near a
sum are not a total; filtered plans untouched; percent_of proof fails when the figures do not add up; section header with figures left
alone; ambiguous partial label not mapped; page cross-check accepts only the three honest causes (changed digit, unconfirmed clip, different
wider text all still disagree); non-band label not parsed; unqualified money caption still applies to every column.

## Not done

WP-6 typed column enumeration in the plan schema and the planner prompt change for composed operations (percent of total, ratio, gap =
difference of max and min, percent change across period columns): not implemented, because their effect needs a real model to measure and
none was allowed. Invented schema fields are already rejected (`extra=forbid`). Requested rounding is applied to the displayed figure only.
