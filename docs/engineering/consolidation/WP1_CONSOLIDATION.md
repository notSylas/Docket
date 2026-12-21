# Repository consolidation (WP-1), 2026-12-21

This is the record of how the nine historical checkouts became one development checkout. It changes layout and adds history; it changes no behaviour.

## The canonical checkout

| | |
|---|---|
| Path | `/home/pc/Desktop/Rajdeep_Dev/Docket` |
| Branch | `consolidation/wp1-canonical-2026-12-21` |
| Base | `59610c9` on `feat/renaissance-tauri` (the one commit that contains every tracked subsystem) |
| Not pushed | nothing in this chain exists on `origin` |

Launch (test data only; the library at `~/.local/share/docket` is never used):

```bash
cd /home/pc/Desktop/Rajdeep_Dev/Docket
make doctor                      # checks the pieces
./docket start --demo            # service + egui desktop on made-up data (default Ollama qwen3:14b)
./docket start --demo --ui web   # the experimental KIVON window (Tauri)
./docket stop --demo
```

`app/docket.sh`, `app/dev.sh`, `app/kernel.sh`, `app/alpha.sh` and `app/kivon-rc.sh` still work and forward to `tooling/launch/`.

## Commits on the branch

1. **Monorepo layout.** `app/docketd`, `app/docket-proto` to `crates/`; `app/docket-app` to `apps/desktop-legacy`; `app/kivon-ui` to `apps/desktop`; `backend` to `services/document-worker`; `voice-rd` to `services/voice`; browser, visual, inference workers to `services/`; launchers and `alpha` to `tooling/`. 1,017 pure renames (identical bytes), the rest rewrites paths in manifests, scripts, tests and docs. Two docketd unit tests (`socket.rs`, `web.rs`) now wait out a child that still holds a file between fork and exec; no runtime code changed.
2. **Unique research record.** 898 text files that existed only as untracked files in `Local_Agent`, plus `tooling/link-resources.sh` and the manifest below.
3. This document.

## What was classified (all 1,261 unique untracked files)

The full list, with category and decision per file, is `untracked-import-manifest.tsv`. None of the 1,261 paths existed in Docket, so nothing was overwritten.

| Category | Files | Decision |
|---|---|---|
| Architecture and engineering documentation (docs 23-52, the Docket x OpenSky report) | 50 | committed |
| Research and evaluation infrastructure (agentic R2, screening, M1-M8 harnesses and ledgers, provenance of third-party snapshots) | 405 | committed |
| Research and evaluation infrastructure (voice results) | 171 | committed |
| Frozen snapshots kept as evidence (`research/semantic-integration-2026-12-17/frozen-src`, `research/agentic-r2/kernel` without its build output) | 273 | committed; not part of any build |
| Generated artifacts (source tarballs, build output, screenshots, audio) | 259 | **not committed**; stay in `Local_Agent` and in the WP-0 backup |
| Third-party clones and wheels (`research/external-tech-eval/sources`, `wheels`) | 102 | **not committed**; external |
| Stray `#/docket.sqlite3` (unknown content, not opened) | 1 | **not committed**; archived |
| Active product source | 0 | every product source file is already in `59610c9` |
| Private data, credentials, model weights, virtual environments | 0 committed | scanned: no key, token or password pattern, no real mail address (only `.example` fixtures) |

Not unique, not imported: about 330 other untracked files in `Local_Agent` are older or identical copies of files tracked at `59610c9` (kernel, browser and voice snapshots), and its 24 modified files are earlier chain snapshots. They remain in `Local_Agent` and the backup.

### Side branches and the stash (kept as they are, none merged)

Merging any of these would change retrieval or answering behaviour or revive superseded work, which this package does not allow. Each stays a branch for later, separate decisions.

| Branch | Ahead | Class | Why not merged |
|---|---|---|---|
| `m-b1-safe-routing` | 15 | experimental product source | routing change; needs its own evaluation |
| `e-a1-retrieval-ladder` | 9 | experimental product source | retrieval change (KAG-lite) |
| `rr-csv-row-evidence`, `rr-csv-agg-guard`, `exp/csv-row-evidence-v2` | 6, 1, 2 | experimental product source | CSV answering behaviour |
| `acc-step3` | 4 | experimental product source | arithmetic post-processing of answers |
| `exp/named-document-first`, `exp/retrieval-vector-slots`, `kag-lite-2` | 2, 1, 1 | experimental product source | retrieval behaviour |
| `rc/dev-preview-4` | 1 | superseded | Developer Preview 4 notes |
| `preserve/*` (6) | 1 each | superseded or work in progress | preserved uncommitted work from earlier checkouts |
| `stash@{0}` "consolidation-2026-12-01-main-uncommitted" | 1 | work in progress | unchanged |

## Conflicts found and left in place (not resolved)

- **Two desktop UIs.** egui (`apps/desktop-legacy`, default) and Tauri/React (`apps/desktop`). Both kept; `--ui` chooses.
- **Two orchestration paths.** The Tauri window calls the daemon's kernel; the voice gateway posts `/v1/ask` itself. Three follow-up resolvers exist. Not reconciled (decision record WP-5).
- **Two copies of the generation ledger.** `research/inference-ledger.jsonl` exists in `Local_Agent` and, as an ignored copy, in Docket. Runs started from Docket count in Docket's copy only.
- **Frozen sources inside the repository.** Two directories hold old copies of product code as evidence. Search tools will find duplicates there.
- **Historical absolute paths** (`/home/pc/...`) remain inside recorded research results; they are records, not configuration.
- **Browser environment.** Docket has its own real `services/browser-worker/.venv`; the older worktrees each have another.

## Runtime resources outside Git

Nothing here was moved. `tooling/link-resources.sh` lists them and, with `--apply`, creates missing links only. `DOCKET_RESOURCE_ROOT` names the folder that holds them (default: the sibling `Local_Agent`).

| In this checkout | Points to | Size / note |
|---|---|---|
| `services/document-worker/.venv` | `Local_Agent/backend/.venv` | tests, OCR |
| `services/document-worker/.venv-worker` | `Local_Agent/research/external-tech-eval/.venv` | launched service (`DOCKET_WORKER_PYTHON` overrides) |
| `services/voice/.venv`, `.venv-kivon`, `.venv-pocket`, `.venv-supertonic`, `.venv-kitten` | `Local_Agent/voice-rd/...` | about 7 GB |
| `services/voice/models`, `services/voice/build` | `Local_Agent/voice-rd/models`, `build` | 17 GB of speech models, native development files |
| `~/docket-m7-models`, `~/docket-m7-llama` | read through `QWEN4_DIR`, `LLAMA_SERVER` | optional Qwen4 |
| Ollama `qwen3:14b`, `qwen3-embedding:0.6b` | system | required |
| `services/browser-worker/.venv`, `services/visual-worker/vendor`, `apps/desktop/node_modules` | real folders in this checkout | rebuilt from manifests if lost |

Consequence: until the 24 GB of environments and models are relocated (a separate decision), **`Local_Agent` must stay where it is.** Virtual environments contain absolute paths and system `python3.12`; they cannot simply be copied.

## Worktrees

All nine still exist and are untouched. The eight historical ones are strict prefixes of `59610c9`; their remaining links point into `Local_Agent` and keep working. Retiring any of them is a later, separate decision.

## Verification (2026-12-21, no model calls, no library touched)

| Check | Result |
|---|---|
| `git fsck --connectivity-only` | clean (dangling objects only) |
| Source completeness | all 2,371 files of `59610c9` accounted for: 1,010 renamed, 17 edited, 2 removed (their content lives in `Cargo.toml` and the root `.gitignore`) |
| Renames | 1,017 at 100 percent identical content |
| Cargo workspaces | all three resolve (`Cargo.toml`, `apps/desktop/src-tauri`, `services/voice/runtime`) |
| Python package | 4,733 tests collect; 499 selected tests pass (eval kit, plan schema, tiered ingestion, corpus integrity, document parser wrapper) |
| docketd | 88 unit tests pass (1 ignored measurement); 132 kernel integration tests pass against the fixture worker (daemon, worker, kernel API, approvals, mail fixture, browser, OCR and private display workers through the new paths) |
| Renaissance window | 4 web tests, type check and production build pass; 7 Tauri tests pass |
| Voice | 188 Python tests pass (2 skipped); runtime binary present; models present |
| Worker suites | browser adapter, private display, inference gate, ledger: all pass |
| Entry points | `./docket help`, `app/docket.sh help`, `make origin`, `make doctor`: all sections ok |
| Symlinks | 9 links in Docket resolve; no broken link in any of the nine worktrees |
| Originals | 9 worktree HEADs, 115 refs, stash and the library folder unchanged |

Not exercised: a full start of the product, a model call, the voice runtime with a microphone or speaker, the Tauri window on screen, live Gmail, the full Rust and Python suites, the voice runtime's Rust tests (they need the native development files). No claim of functional equivalence is made for these.
