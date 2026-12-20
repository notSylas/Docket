# Sprint journal, 2026-12-17 (nothing committed)

## Phase 1: protection and baseline
- HEAD ebbd6f8 on feat/pdf-table-recovery. Backup of all uncommitted source: local-archive/sprint-2026-12-17/.
- Baseline: 16/42 (current defaults, results/planner_defaults.json), scratch library data/scratch-library.
- Path: ask -> (table path, only without history) candidates -> planner -> check_plan -> check_only_table -> engine -> render; else text path.
- Machine: an out-of-memory crash at 00:35 came from running a library rebuild and tests together. Heavy jobs now run one at a time, capped at 10 GB.

## Phases 2 and 3: causes and oracle isolation
- 26 records in results/table_diagnostics.json. See docs/research/upgrade/52.
- Evidence complete for all 23 table failures. Model plan 0/23 -> 11/23 with period binding -> 14/23 with typed schema.
- Model calls before this sprint brief: 60 (results/table_ledger.json). Sprint budget: 120 new, 0 used so far.

## Phases 4-6

- Three settings, all off by default. Details and totals: docs/research/upgrade/52-table-reasoning-validation-recovery.md.
- Read-only review: 12 defects, 4 able to give a wrong answer. All fixed with tests.
- Oracle rebuild: one-process import exceeds 14 GB; bench/oracle_import.py imports only the needed documents, one per process.
- Oracle found one regression (s09, forecast column in a file not named forecast). Fixed. Oracle 17/20 and controls 11/11, off and on.
- demo/scratch-env.sh now lets the three settings through; it cleared them before.
