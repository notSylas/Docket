# Docket: shared rules for coding agents (Claude, Codex and others)

## Source of truth
- Repository: `/home/pc/Desktop/Rajdeep_Dev/Local_Agent/Docket` (standalone; `Local_Agent/` is a plain workspace folder). Remote `origin`: github.com/notSylas/Docket (nothing is pushed without being asked).
- Branch: `rust-app`, the canonical development baseline (and the default branch on GitHub). Start every change from it on a short-lived `feat/`, `fix/`, `migration/` or `release/` branch, then merge back. `main` is kept as it is; do not merge into it unless asked.
- Other checkouts (everything under `../Archive`) are history. Do not develop there.
- One agent per branch and working folder. Parallel work uses `git worktree add` with non-overlapping files; commit with explicit paths.

## Where things live
| Path | What |
|---|---|
| `frontend/`, `desktop/` | React pages; Tauri shell (`desktop/tauri`) and egui fallback (`desktop/legacy`) |
| `agent/daemon`, `agent/protocol` | `docketd` (trusted Rust service; crate names unchanged) and `docket-proto` |
| `agent/intelligence/core` | `docket-core`, the migrated Rust execution |
| `agent/python` | the Python package `docket`: `intelligence/`, `documents/`, `knowledge/`, `inference/`, `operations/`, `core/`, `interfaces/` |
| `agent/inference`, `agent/cli` | model server launchers, terminal client |
| `voice/`, `browser/`, `computer-control/` | speech; sandboxed browser; desktop control with the private display and OCR in `visual/` |
| `config/`, `tests/`, `evals/`, `scripts/`, `packaging/`, `docs/` | settings, fixtures and test apps, evaluation, launchers and QA, release files, documentation |
| `research/ledgers/docket-generations.jsonl` | append-only ledger of real model requests; never rewrite it |
| `../Research`, `../Archive`, `../Artifacts` | past research, legacy code and backups, packages and QA output |
| `../Audit`; outside the workspace: `../../Docket-Independent-Qualification`, `../../qualification-*` | independent review; never open answer keys or withheld corpora |

Reports and design documents written before 24 December 2026 use the old paths (`services/document-worker` is `agent/python`, `crates/docketd` is `agent/daemon`, `tooling/` is `scripts/`).

Separate Cargo workspaces: the root, `desktop/tauri`, `voice/runtime` and `computer-control`; their lockfiles resolve shared crates to different versions.

## Commands
- Launch: `./docket start --ui web --data ~/docket-try` (stop: `./docket stop --data ~/docket-try`). Needs Ollama.
- Check: `make doctor`, then targeted tests for what you touched (see Development policy). See `docs/development/DEVELOPMENT.md`.
- Python runs with `PYTHONPATH=scripts/alpha:agent/python/src`.

## Rules
- Test data only. Never open, move or migrate the real library (`~/.local/share/docket`), the installed copy (`~/.local/opt`), real mail, credentials or a browser profile.
- Count real model calls: `ALPHA_GEN_LOG` = the ledger, `ALPHA_GEN_CAP` = the number the person authorized. No calls without one.
- Tests use `agent/python/tests/isolation.py`: a binary built here (`DOCKET_TEST_DOCKETD` to name one), scratch data, socket and
  runtime folders, `DOCKET_ISOLATED=1` (the daemon then refuses any default or installed path). Never find a program on PATH.
- Verification fails closed. Do not weaken a sandbox, approval check, validator or grader, and do not add shell or file access to a web window.
- Stage files by name. No push, merge to remote, reset, clean or force without being asked. No attribution lines in commits.
- No dependency upgrades or new frameworks without approval. Stop only processes you started.

## Development policy (25 December 2026)
Docket is an experimental product, not a maintained production release. Favour working functionality, speed,
maintainability and intelligence improvements. Testing supports development; it does not dominate it.
- For a change: run only the tests directly related to it, compile the affected Rust components, do one basic smoke
  check of the application, and commit locally.
- Record other failures as technical debt in `docs/development/TECHNICAL_DEBT.md`; do not keep investigating unrelated or
  historical ones.
- Full regression, packaging verification and independent qualification belong to a dedicated release milestone. Do not
  wait for GitHub CI before continuing independent development.
- Use parallel subagents for independent implementation work.
- Unchanged: security, authorization and evidence verification are not weakened; the Python path stays available as the
  fallback; restricted qualification data is never opened; nothing is pushed without separate approval.

## Rust migration
Incremental, one subsystem at a time, Python kept until Rust has shown the same behaviour. Done so far: `agent/intelligence/core` (typed
contracts, exact decimal execution of table arithmetic with operand checks, derivation and citation verification) behind
`rust_execution` = `python` (default) | `shadow` | `rust`; see
`agent/intelligence/core/README.md`. Not a wholesale rewrite; `docs/architecture/RUST_PLATFORM_ARCHITECTURE.md` is the reference.
