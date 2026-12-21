# INT-01B — correctness closure and runtime reliability (2026-12-21)

Baseline `45f07cb`. Branch `consolidation/wp1-canonical-2026-12-21`.

## 1. Inference preflight
- `Settings` refuses `gen_model` / `embed_model` set to `null`, `none`, `nil`, `undefined` or an id with spaces when it loads. A blank value is no value and the default stands (an existing, tested rule: an empty environment variable is not a source).
- The gateway refuses to send a request for a null or blank model (`InferenceConfigError`, generation, stream, embedding, vision); the table and answer paths treat it, a refused generation and a provider outage as terminal.
- `infra/inference/preflight.py`: `check` / `require` validate the model ids, required modules, the provider's model list (`/api/tags`, not a generation) for both models, and the ledger implementation and destination. The worker runs the offline part at start-up and exits with status 2 on a problem.
- The bounded run called `require` before the first request and stopped on a configuration or provider error. The 13 historical failed ledger lines are untouched.

## 2. Ledger dependency
The shared worker environment's `.pth` appends the earlier checkout's `app/alpha` to `sys.path` and imports its `ledger`. Because it appends, a `PYTHONPATH` that starts with `tooling/alpha` makes the canonical module win; the launchers already do that, plain runs and my earlier harness did not. Resolution: `preflight.ledger_state` reports the loaded implementation, `docket config` shows it, a worker that is counting generations refuses to start with another implementation, and a historical destination is refused. The environment itself was not changed. Complete isolation needs a packaging change to that environment (remove the hook or install this checkout's guard). Documented in `docs/development/CONFIGURATION.md`.

## 3. a072 / a075: root cause
First divergence found by toggling one flag at a time on the replay: `physical_units_enabled`. In its branch of `combine.align`, two figures that state no unit were refused ("the operands do not establish a unit") even when both came from one table, while the non-physical branch lets figures of one table share its unit. The refusal turned the requested difference or percent change into a plain operand report, which was returned as `answered`. Fix: figures of one table share its unit for difference, sum, compare and percent change in both branches (a ratio of unitless figures is still refused, as an existing test requires). Both now give the combined figure under full `kernel-alpha`: a072 -12.98%, a075 -360.
Second, smaller defect: a requested combination that cannot be computed was rendered like a success. The answer already says so (existing, tested partial-evidence behaviour), and the record now carries `combination_computed: false` and the reason. I tried refusing outright and reverted it: two existing tests encode a deliberate "report the operands and say why nothing was computed" for percent-of an unrelated total and for a scale stated by one source only.
Third: the reversed-direction answer showed correct arithmetic under wrong labels ("later - earlier"); the wording is now base/comparison.

## 4. Fallback safety (a097)
With the oracle replay, a097 now ends in a limitation. The prose fallback after "no table operation fits" is refused when (a) the question builds a figure (total, after, increase, revised, plus, ...) or (b) a document that would supply the prose holds a stored table, or (c) the refusal is not the `not_applicable` category. The earlier route for a table that was not engaged is unchanged. A prose question with no table in the document (the notice-days question) still falls back. a078's oracle replay still takes the older not-engaged prose route (unchanged since the baseline; I did not widen the package to change it). No general table-plus-prose engine was added.

## 5. Thirteen cases (kernel-alpha)
| id | status |
|---|---|
| a018 | Fixed in real end-to-end (INT-01 run) |
| a019 | Fixed under replay. Real: the model planned a lookup of two columns instead of a maximum; the validator refused it ("asks for a highest or lowest value"). Model planning error, safe |
| a038 | Fixed in real end-to-end (INT-01 run) |
| a049 | Fixed under replay. Real: the model again planned a sum across the two years' files; the validator refused it and the ordinary path was tried (not run to completion). Model planning error |
| a053 | Real: planner said no operation, prose answered with citations: Brightwave 60 days, Altamira 90-day non-renewal, hedged about a termination period. Fixed (route); answer partly hedged |
| a058 | Fixed in real end-to-end: 10,496,500 cited |
| a059 | Fixed in real end-to-end (INT-01 run); reversed direction probe real: -5.60%, base 2024 as asked |
| a072 | Fixed under replay under full kernel-alpha (-12.98%); real model plan not run |
| a073 | Unresolved (vocabulary) |
| a075 | Fixed under replay (-360); the real model's earlier plan used the wrong filter column, not re-run |
| a078 | Unresolved |
| a085 | Unresolved (docx execution, out of scope) |
| a097 | Safe limitation under replay; no real run (the fallback does not have complete evidence, so none was warranted) |
No regressions seen.

## 6. Deterministic tests
Python: 4824 passed, 27 skipped (full run after the last substantive change; the final wording change was followed by 1079 selected table, combine, period, semantic and INT-01 tests, all passing). New `tests/unit/test_int01b_closure.py` (28 tests): null and blank model ids, environment precedence, gateway sends nothing for a null model, preflight problems (missing model, provider down, model not held, historical ledger implementation or destination), combination sharing a table's unit, ratio still refused, marked record, fallback categories with invented documents. Existing wrong-operation mutation tests (INT-01) still pass. Rust unchanged since the last passing run (`cargo check` clean).

## 7. Real-model results (preflight passed first)
a058 correct; reversed direction correct (-5.60%); missing-year probe ("... in June?" with no year) refused with "names the month but no year; say which year", no figure; a053 answered with citations; a019 and a049 refused safely after wrong model plans.

## 8. Generation use
INT-01B: 7 qwen3:14b generations (a019 1, a058 1, a049 1 plus one blocked second call that was never sent, a053 2, reversed direction 1, missing-year 1), ledger lines 34-40; 1 of the 8 left unused. Ledger total 40 (Activity 1: 6, WP-11: 11, INT-01: 16 including the 13 failed `null` requests, INT-01B: 7).

## 9. Remaining limitations
- Model plan errors persist (a019 lookup, a049 cross-file sum, a075 filter column); the validators catch them but nothing recovers the right plan.
- a078's not-engaged prose route and a073, a085 are untouched.
- A reported-but-not-computed combination is still an `answered` status with an explicit statement and a record flag.
- The worker environment hook remains until the environment is repackaged.
- Nothing here is qualification evidence.

## 11. Closure
INT-01: **PARTIAL**. The runtime and profile defects are closed and the fallback is safe, but the real-model result is mixed (a019 and a049 fail safely on model plans) and the remaining open items above stand.
