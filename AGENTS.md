# Docket: shared rules for coding agents (Claude, Codex and others)

## Source of truth
- Repository: `/home/pc/Desktop/Rajdeep_Dev/Local_Agent/Docket` (standalone; `Local_Agent/` is a plain workspace folder). Remote `origin`: github.com/notSylas/Docket (nothing is pushed without being asked).
- Branch: `main`. Start every change from it on a short-lived `feat/`, `fix/`, `migration/` or `release/` branch, then merge back.
- Other checkouts (everything under `../Archive`) are history. Do not develop there.
- One agent per branch and working folder. Parallel work uses `git worktree add` with non-overlapping files; commit with explicit paths.

## Where things live
| Path | What |
|---|---|
| `apps/` | `desktop` (Tauri, the main window), `desktop-legacy` (egui fallback), `cli` |
| `crates/` | `docketd` (trusted Rust service), `docket-proto`, `docket-core` |
| `services/` | `document-worker` (Python engine), browser, visual, workspace, `inference`, `voice` |
| `config/`, `tests/`, `testapps/`, `evals/` | runtime settings, fixtures, development evaluation |
| `tooling/`, `packaging/`, `docs/` | launchers and QA, release files, current documentation |
| `research/ledgers/docket-generations.jsonl` | append-only ledger of real model requests; never rewrite it |
| `../Research`, `../Archive`, `../Artifacts` | past research, legacy code and backups, packages and QA output |
| `../Audit`; outside the workspace: `../../Docket-Independent-Qualification`, `../../qualification-*` | independent review; never open answer keys or withheld corpora |

## Commands
- Launch: `./docket start --ui web --data ~/docket-try` (stop: `./docket stop --data ~/docket-try`). Needs Ollama.
- Check: `make doctor`, then the suites for what you touched; `make -j4 test` before merging. See `docs/development/DEVELOPMENT.md`.
- Python runs with `PYTHONPATH=tooling/alpha:services/document-worker/src`.

## Rules
- Test data only. Never open, move or migrate the real library (`~/.local/share/docket`), the installed copy (`~/.local/opt`), real mail, credentials or a browser profile.
- Count real model calls: `ALPHA_GEN_LOG` = the ledger, `ALPHA_GEN_CAP` = the number the person authorized. No calls without one.
- Verification fails closed. Do not weaken a sandbox, approval check, validator or grader, and do not add shell or file access to a web window.
- Stage files by name. No push, merge to remote, reset, clean or force without being asked. No attribution lines in commits.
- No dependency upgrades or new frameworks without approval. Stop only processes you started.

## Rust migration
Incremental, one subsystem at a time, Python kept until Rust has shown the same behaviour. Done so far: `crates/docket-core` (typed
contracts, exact decimal execution of table arithmetic) behind `rust_execution` = `python` (default) | `shadow` | `rust`; see
`crates/docket-core/README.md`. Not a wholesale rewrite; `docs/architecture/RUST_PLATFORM_ARCHITECTURE.md` is the reference.
