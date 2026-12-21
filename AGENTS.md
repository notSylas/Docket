# Instructions for coding agents

Read `docs/architecture/OVERVIEW.md` for the layout and `docs/development/DEVELOPMENT.md` for commands.

## Check your work
- `make doctor`, then the suites for what you touched; `make -j4 test` before a checkpoint.
- Python runs with `PYTHONPATH=services/document-worker/src:tooling/alpha` (the `Makefile` sets it).
- `make lint` has findings that predate the current layout; do not add to them.

## Rules
- Test data only. Never open, move or migrate the real library, real mail, credentials or a browser profile. Use a new scratch folder with `--data`.
- Do not read or run sealed evaluation sets. Do not edit recorded evidence in `research/` or `evals/`.
- No model calls unless the person has authorized a number; cap them with `ALPHA_GEN_CAP`.
- Do not weaken a sandbox or an approval check, and do not add shell or file access to a web window.
- No dependency upgrades or new frameworks without approval.
- Stage files by name. No push, merge, reset, clean or force without being asked.
- Stop only processes you started. A Qwen4 server may belong to someone else's running session.
