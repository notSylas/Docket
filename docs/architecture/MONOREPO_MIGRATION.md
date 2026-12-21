# Monorepo consolidation: migration report (2026-12-20)

**Recommendation:** the new worktree is suitable as the primary workspace for development, once you have reviewed the uncommitted changes and tried the two windows yourself. Read "Limitations" first: it still links its large environments to earlier worktrees, so those must not be removed yet.

## 1. Where this started

| | Branch | HEAD |
|---|---|---|
| Original repository (not modified) | `feat/pdf-table-recovery` | `d030b20` |
| Latest implementation | `feat/renaissance-tauri` | `59610c9` |

## 2. Phase 2A checkpoints

| Commit | Content |
|---|---|
| `2cf161f` | interpretation fixes; trusted consent for memory and schedules |
| `f530789` | the Tauri and React window |
| `59610c9` | reports, evidence, experiments, synthetic screenshots |

## 3 and 4. New branch and worktree

Branch `refactor/monorepo-consolidation`, based on `59610c9`, in the `Docket` folder next to the original repository. The migration itself is **not committed**. Nothing was pushed or merged.

## 5. Directory tree

```text
apps/       cli, desktop, desktop-legacy
crates/     docket-proto, docketd
services/   browser-worker, document-worker, inference, visual-worker, voice, workspace-apps
tooling/    alpha, launch, ci-local.sh, keyring_key.py, migrate_layout.py
tests/      fixtures
config/     kernel-settings.json
app/        forwarding scripts only
archive/ design/ docs/ evals/ packaging/ research/ .github/
Cargo.toml  Cargo.lock  Makefile  docket  AGENTS.md  CLAUDE.md  README.md  LICENSE
```

Differences from the proposed layout, with reasons: [ADR 0002](../adr/0002-polyglot-monorepo.md).

## 6. Old to new

| Old | New |
|---|---|
| `app/kivon-ui` | `apps/desktop` |
| `app/docket-app` | `apps/desktop-legacy` |
| `app/kernel/chat.py` | `apps/cli/chat.py` |
| `app/docketd`, `app/docket-proto` | `crates/` |
| `app/Cargo.toml`, `app/Cargo.lock` | root |
| `backend` | `services/document-worker` |
| `app/browser`, `app/visual`, `app/testapps`, `app/inference` | `services/browser-worker`, `visual-worker`, `workspace-apps`, `inference` |
| `voice-rd` | `services/voice` |
| `app/alpha`, `app/keyring_key.py` | `tooling/` |
| `app/*.sh` | `tooling/launch/` (old names forward) |
| `scripts/*` | `tooling/` |
| `app/kernel/mailbox.json`, `project-docs` | `tests/fixtures/` |
| `work/theme-exploration` | `design/theme-exploration` |
| `app/.gitignore` | merged into the root `.gitignore` |

Two files are copies, not moves, so the research records stay intact: `config/kernel-settings.json` and `services/inference/llama.sh`.

## 7. Active components

The inventory with entry points and dependencies is in the [overview](OVERVIEW.md). Other classes: `evals/` is evaluation infrastructure and recorded results; `research/`, `archive/`, `design/` are historical and reference material; environments, models and `vendor/` are external dependencies; `target/`, `dist/`, `node_modules/` are generated; libraries and `.kernel/` folders are runtime data outside the repository. One folder of unknown ownership (`#/`) exists only in the original checkout and was not read, moved or committed.

## 8. Dependency changes

None. No package was added, upgraded or downloaded. `Cargo.lock` is byte-identical after moving to the root; the other lockfiles and `package-lock.json` are unchanged. Existing Python environments are linked, and `node_modules`, the browser environment and Xvfb were copied.

## 9 and 10. Commands

| Purpose | Before | Now |
|---|---|---|
| Start | `app/docket.sh start --demo --ui web --qwen4` | `./docket start --demo --ui web --qwen4` |
| Stop | `app/docket.sh stop --demo` | `./docket stop --demo` |
| Build the service and egui | `cd app && cargo build` | `make build-rust` |
| Test | several folders | `make -j4 test` |
| Engine only | `cd backend && pytest` | `make test-python` |
| Install the CLI | `pipx install ./backend` | `pipx install ./services/document-worker` |

## 11. Test results

| Suite | Before | After |
|---|---|---|
| Service, protocol, egui (`--locked` after) | 502 passed, 1 ignored | 502 passed, 1 ignored |
| Tauri window (Rust) | 7 | 7 |
| Web page tests, type check, production build | pass | pass |
| Engine | 4,696 passed, 27 skipped, **9 failed** | 4,706 passed, 27 skipped, 0 failed |
| Voice (Python) | 188 run, 2 skipped | 188 run, 2 skipped |
| Voice runtime | 44 | 44 |
| Browser, visual, ledger, gate | pass | pass |

The collected engine tests are identical before and after (4,733 names). The pass count is one higher than the baseline total because that run predates a test added during Phase 2A.

Fixed along the way, all in tests:
- **Nine engine failures:** `tests/e2e` and the E7 test each import a module called `harness`; whichever came first won. The E7 test now loads its file by path under its own name.
- **Intermittent socket test** (3 of 120 runs): a child started by another test briefly held the old listener. The test now allows up to one second.
- **Intermittent browser-session test** (1 of 120 runs, not previously known): the freshly written script was "text file busy" for the same reason. After both changes, 120 runs had no failure.

Also checked: the web and egui launches from the new tree import the seven sample documents, report status and open their windows; `docket --version` and `docket doctor` work; the launchers' Python loads from this checkout.

**Window exit crash.** The real Tauri window was opened by the service, held for 30 seconds and closed, 16 times in a row, on this machine's default graphics setup with the Phase 2A mitigation active. All 16 closed cleanly, with no memory-corruption message in the service log. The system's crash folder gained nothing; it already holds an older report for the same web process, which may stop a new one being written, so the log is the better evidence. This is not proof the crash is gone: the fault is in a vendor graphics library, and the earlier measurement was 7 aborts in 36 sessions of a probe window, never remeasured on the real one without the mitigation.

**Lint, unchanged by this work:** `cargo fmt --check` reports the same 2,001 differences and `clippy -D warnings` the same 7 errors before and after. The CI lint job would fail on either tree.

The egui window was also opened and closed twice from the new tree.

## 12. Phase 2A real-model verification

All 16 authorized generations were used during Phase 2A. Correct: a general chat answer, a cited document answer, a reminder scheduled only after consent, a memory correction, recall and forgetting, a history answer, reading a watch, notices, reading mail, three fresh reads and a calculation from the sample sheets. Not verified: whether "send" versus "draft" is told apart, and one original wording. **Failed:** a freshly worded correction ("Ivo looks after the clay deliveries now instead of Mara") was read as a statement and nothing was offered. The first watch run also exposed a defect in the new consent check, which was fixed and tested.

## 13. Confirmation vulnerability

Fixed. In the web window, typed "save it" or "schedule it" no longer carries anything out. A native dialog opened by the service confirms a specific proposal once, within 15 minutes, and is refused if the record changed. Declining by typing still works. The egui window is unchanged.

## 14. Remaining runtime dependencies

Ollama with its two models; for `--qwen4`, llama.cpp and the Qwen4 files in the home folder; WebKitGTK and GTK; bubblewrap; a desktop keyring for `--encrypt`; the environments listed in the [development guide](../development/DEVELOPMENT.md).

## 15. Historical material

`research/`, `archive/`, `evals/` records and every earlier branch, worktree and stash are preserved. Frozen scripts still name old paths; run them from a checkout of the commit they name. Five active evaluation helpers were updated to find the engine: `scale_guard.py`, `bench_ingest.py`, `bench_tiered.py`, `lane_b.py`, `run_lane_b.sh`, and the voice benchmarks under `services/voice/bench`.

## 16. Limitations

- Python environments, voice models and voice build files are **links** into the original and Phase 2A worktrees. Removing those folders would break this one. Recreating them needs installs you have not authorized.
- Those environments also load a small call-counting module from the original checkout at interpreter start; the launchers and `make` override it with this checkout's copy. Running them by hand without `PYTHONPATH` would not.
- Not verified: building the wheel or running `packaging/` (the build backend is not installed here), the CI workflow on GitHub, a fresh clone without the linked environments, live voice with a microphone, `--qwen4` from the new tree (your session was using the server), and `--encrypt`.
- The voice demo and benchmark scripts had their paths updated but were not run.
- Historical documents and some help text still mention `app/` paths.
- One Qwen4 server is shared per user, so stopping a `--qwen4` data folder stops it for all sessions. This predates the move.

## 17. Rolling back

Nothing outside the new worktree depends on the migration. To discard it, keep working in the Phase 2A worktree at `59610c9`, and remove the `Docket` worktree and the `refactor/monorepo-consolidation` branch when you choose to. Do not delete the folder by hand while it holds changes you want.

## 18. Inference used

Phase 2A: 16 of 16 authorized local generations. Consolidation: 0. No paid or external inference, and no model download.
