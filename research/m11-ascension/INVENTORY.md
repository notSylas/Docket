# Inventory

Committed locally on `feat/m11-ascension` (`M11_CHECKPOINT.md`).

**New source:** `app/docket.sh`, `app/keyring_key.py`, `app/docketd/src/kernel/{about,embed,style,vault}.rs`,
`app/docketd/tests/ascension/`, `app/docket-app/src/ui/{home,home_tests}.rs`.

**Changed source:** kernel modules, desktop views, `app/docket-proto/src/client.rs`, `app/kernel.sh`,
`app/inference/qwen4.sh`, `backend/.../services/sources/removal.py` and its test. `git diff --stat` lists them.

**Records here:** documents; harnesses `run.py`, `perf.py`, `stability.py`, `retrieval.py`, `audio.py`, `shots.py`; case files
and results; `FROZEN.txt` (held-out candidate), `SOURCE_HASHES.txt` (final); `screens/`; `logs/`; `ledger.jsonl`.

**Reproduce:** from this folder, start the model (`../m7-cognition2/llama.sh start 8192 --fit-target 4300 --mmproj
~/docket-m7-models/mmproj-Qwen4-35B-A3B-BF16.gguf`), then `run.py CASES.json CATEGORY OUT.json` with `backend/.venv/bin/python`.
`stability.py`, `audio.py memory|heard` and `retrieval.py` need no generative model. Tests: `cargo test --offline --workspace`
in `app/` and `voice-rd/runtime/`; `pytest tests --ignore=tests/gpu` in `backend/` with `PYTHONPATH` set to this worktree's
`backend/src`; `tools/run_tests.py` in `voice-rd/`.

**Test totals:** Rust workspace 493 passed, 1 ignored (timing); Python backend 4,705 passed, 26 skipped, `tests/gpu` not run;
voice runtime 44; voice gateway 188 (2 skipped); browser 14; provider 2; display 8; alpha 1. The backend suite ran before the
last kernel-only edits; the service tests ran after them.
