# Inventory

## New

- `app/kivon-ui/`: page (`src/`, `test/`, package files and lockfile) and window (`src-tauri/`)
- `app/docketd/tests/renaissance/mod.rs`
- `research/renaissance-p2a/`: reports, `experiments/`, `evidence/`, `screens/`

## Changed

- Launcher: `app/docket.sh`, `app/kernel.sh`
- Daemon: `kernel/{cognition,memory_turn,schedule,schedule_turn,visual}.rs`, `tests/kernel.rs`
- Python: `prompts/query.py`, `services/tables/answer.py`, `tests/unit/ingestion/test_table_engine.py`
- Test instrument only: `app/inference/gate.py` (scripted worker replies and delays)

## Do not commit

Links to other worktrees' environments, needed to run from here: `backend/.venv`, `research/external-tech-eval/.venv`,
`voice-rd/{.venv,.venv-kitten,.venv-kivon,.venv-pocket,.venv-supertonic,build,models}`, `app/visual/vendor`.
They show as untracked, so `git add -A` would pick them up. `app/browser/.venv` is a copy and is ignored.

Other worktrees, branches and the stash were not modified. The Phase 1 dossier stays untracked in the M11 worktree.
