# 52. Table reasoning and validation recovery (2026-12-17)

## A. Verdict

**NO-GO** for enabling by default or for any qualification claim. **CONDITIONAL GO** for further testing behind the
flags.

| | Current defaults | With the three settings |
|---|---|---|
| First development set (42) | 16 | 36, assembled from several runs |
| New set, first score (30) | 12 | 14 |
| New set, after changes made for it (30) | 12 | 25 (tuned on this set) |

The gain on the first set barely carried over to documents it had not seen: **14 against 12**. That is the number that
matters. The primary blocker is that the rules were learned from one file layout at a time.

Settings: `table_period_binding` (new), `planner_typed_schema`, `table_combine`. All off by default.

## B. Causes of the 26 failures

| First cause | Count |
|---|---|
| Stored month `Jun` not accepted for "June" | 13 |
| Total or subtotal row not word for word in the question | 3 |
| Year not matched to a fiscal year | 1 |
| Sum or average plan with extra fields | 4 |
| Planner answered "none" (percent change; table plus memo) | 2 |
| Follow-up: the table path is skipped when there is history | 2 |
| Unresolved: growth question answered "I don't know" by the text path | 1 |

Per-question records: `voice-rd/results/table_diagnostics.json`. Retrieval was not the cause of the 23 table failures:
each had its spreadsheet tables offered to the planner.

## C. Oracle isolation (the 23)

| Condition | Before | With corrections |
|---|---|---|
| A. model's own plan | 0/23 | 20/23 |
| B. complete evidence, same planner | same as A (evidence was already complete) | |
| C/D. hand-written correct plan (diagnosis only) | 0/22 | 16/22 |

The main limit was validation, then the plan schema and missing operations. A new planner was not needed for these.

## D. Changes

`table_period_binding`:

- Months, month ranges and quarter subtotals accepted in other wordings; a month list must be exactly what was asked.
- Fiscal or calendar year of a month row, only where the file prints it; each asked month keeps its own year.
- Actual, budget and forecast are not interchangeable.
- A question naming a memo or deck is not answered from a spreadsheet alone.
- When a series of files cannot be told apart, every file's figure is listed; none is chosen.
- `sum` and `percent_change` between two parts (with `table_combine`).
- Lookups show units and percentages.
- A text answer that cites only another year's row is withdrawn (`August 2024` was answered with August 2025).

Source: `services/tables/periods.py` (new), `question.py`, `query.py`, `answer.py`, `combine.py`, `plan_schema.py`,
`services/query/service.py`, `prompts/query.py`, `core/config.py`, `tests/unit/test_period_binding.py` (new).

A read-only review found 12 defects in these changes, four able to give a wrong answer (percentage change computed
backwards; "April and September" answered with the half-year; one month answered for a range; other-currency columns
listed). All 12 were fixed with tests.

## E. Evaluation

Checks rerun on the final code (no model call):

| Check | Result |
|---|---|
| Computational oracle, new setting off and on | 17 of the 20 questions that have a plan, both ways |
| Oracle negative controls, off and on | 11 of 11 refused |
| Sprint controls (questions that must not get a figure) | 0 of 22 got one |
| Saved answers replayed on both sets | totals unchanged: 36/42 and 25/30 |

- First set: 36 right, 6 false refusals, no wrong answer. 15 of the 36 are text-path answers from a daemon run made
  before the review fixes; they were not rerun (no model calls left for it).
- New set after changes: 20 right, 5 right refusals, 4 false refusals, 1 wrong or partial. Its default run has one
  question missing (`u09`), counted as not right.
- The oracle run found one regression from these changes: a forecast question was refused because the file name did
  not say "forecast", although the table prints a `2026F` column. Fixed, with two tests.
- One setup limit: importing the whole oracle corpus in one process needs more than 14 GB. Only the 24 documents the
  oracle reads were imported, one per process.

- Latency through the real daemon (15 text-path questions): median 9.6 s, maximum 25.8 s. The 5 s simple-query target
  is **not met**.
- Model calls: 118 of 120 in this sprint, after 60 earlier the same night. Daemon calls were counted in Ollama's log.
- Backend suite on the final code: 4315 passed, 9 failed, 15 errors, 2 skipped. The failures and errors are in the two
  files (`test_e7_corpus_integrity`, `test_table_engine_pdf`) that also fail on the untouched commit `ebbd6f8`.
- Voice layer: 67 tests and KIVON 31 tests passed; Rust runtime 16 passed. KIVON was not driven end to end with the
  three settings on.
- Remaining wrong or partial answer on the new set: `u29` ("salaries plus electricity usage") gives the salary alone.

## F. Reproduction

From `voice-rd/`, with `PY=../backend/.venv/bin/python`. Heavy jobs one at a time.

```
python3 bench/sprint_totals.py
python3 bench/table_diagnostics.py
$PY -I bench/oracle_import.py
$PY -I bench/oracle_run.py off
$PY -I bench/oracle_run.py on
REPLAY_FLAGS=PERIOD_BINDING,COMBINE $PY -I bench/table_replay.py controls
DOCKET_TABLE_PERIOD_BINDING=true DOCKET_PLANNER_TYPED_SCHEMA=true DOCKET_TABLE_COMBINE=true demo/kivon.sh type
```

## G. Repository

Branch `feat/pdf-table-recovery` at `ebbd6f8`. **Nothing committed or pushed.** Modified: the backend files in D.
Added: `periods.py`, its test, this report, `voice-rd/bench/table_*.py`, `trace_report.py`, `evalset_*.py`,
`sprint_totals.py`, `text_replay.py`, `voice-rd/evalset/`. The earlier edit to `evals/dqc2/oracle_controls.py` and
other untracked files were left alone. Backup of the uncommitted work taken at 00:57:
`local-archive/sprint-2026-12-17/`.

## H. Remaining work

- Unseen documents: an evaluation set by another author, scored before any change.
- Questions with no operation word never reach the table engine; the text path answers them and can use the wrong row.
- A two-part question can be half answered (`u29`).
- Follow-ups skip the table engine.
- Planner choices still wrong: months laid out as columns; comparing the same month across two files.
- `sum` cannot detect a summary sheet that already holds the detail it is added to.
- Latency.
