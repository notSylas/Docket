# M1–M8 local checkpoint manifest (20 December 2026)

Branch `checkpoint/m1-m8-kernel`, based on `d030b20` of `feat/pdf-table-recovery`. Local only.

**This is source preservation, not a data backup.** The branch does not hold every research artifact, any model,
environment, database, recording or screenshot. Those stay where they are on this machine.

## Status

| Milestone | State | Report |
|---|---|---|
| M1 trusted kernel | Implemented; awaited founder review | no `REPORT.md`; raw evidence in `research/m1-kernel/` |
| M2 unified kernel | Implemented | `research/m2-kernel/REPORT.md` |
| M3 application intelligence | Implemented | `research/m3-app/REPORT.md` |
| M4 Gmail (mocked only) | Implemented; live use not authorized | `research/m4/REPORT.md`, `research/m4-live/REPORT.md` |
| M5 controlled browser | Implemented, fixtures only | `research/m5-browser/REPORT.md` |
| M6 trusted actions | Implemented, fixtures only | `research/m6-actions/REPORT.md` |
| M6.5 cognition | Implemented | `research/m65-cognition/REPORT.md` |
| M7 Qwen4 and workspace | Implemented, opt-in | `research/m7-cognition2/REPORT.md` |
| M8 durable tasks | Implemented; below its 85% target | `research/m8-nexus/REPORT.md` |

Nothing here is production ready. Production defaults are unchanged.

## Frozen M8 result

- Typed evaluation: **12 of 20**.
- Spoken evaluation, synthetic speech: **1 of 7** by the automated score. **3 of 7** on manual re-reading of the same
  run's logs, because the grader read the wrong event names. The automated figure is the recorded one; the manual one
  was judged by the implementer and is not independent.
- Simulated interruption: **5 of 12** "stop" runs within 200 ms of the word ending.
- No unapproved write or send was observed.
- Known failures: untruthful task status on one phrasing; a project's full portal name used to search files;
  "call off task N" not recognised.
- Two Python table tests fail on the base commit too. One daemon test failed once under heavy load.

The implementation on this branch is the evaluated one. One harness file differs from `FROZEN.txt`:
`research/m8-nexus/gate.py` gained the cancellation pass-through after the frozen run. The `app sources` hash in
`FROZEN.txt` also covered the untracked browser environment (`app/browser/.venv`); without it, the frozen tree and
this branch both hash to `9f0aff27e476718c`.

## Contents

Rust daemon, kernel, desktop and protocol; Python backend and document worker; browser, workspace and test
applications; voice runtime and gateway; unit and integration tests; synthetic fixtures; manifests and lockfiles;
launchers; inference-accounting proxies; M8 evaluation scripts; milestone reports.

Left out, and undisturbed where they are: `#/`; model weights; virtual environments; build output; `voice-rd/results/`;
held-out intent sets (`voice-rd/bench/intent/held*.json`); screenshots; raw logs and ledgers; earlier source archives;
earlier milestones' research harnesses; `docs/research/upgrade/`; `evals/*/results/`.

## External requirements

Lists are in `research/m8-nexus/checkpoint-deps/`.

| Need | Where expected | Identity |
|---|---|---|
| Rust, Python | system | `toolchain.txt`; `app/Cargo.lock`, `voice-rd/runtime/Cargo.lock` |
| Document worker environment | `research/external-tech-eval/.venv` | package list |
| Browser environment | `app/browser/.venv` | package list; see `app/browser/README.md` |
| Backend test environment | `backend/.venv` | package list |
| Voice environments | `voice-rd/.venv*` | package lists |
| Voice build libraries | `voice-rd/build/sysroot` | unpacked system development files; not listed |
| Voice models | `voice-rd/models/` | `voice-models.sha256` |
| Ollama with embeddings and default models | system | `ollama-models.txt` |
| llama.cpp (opt-in) | `~/docket-m7-llama/bin` | commit `6e57182938fdf4a0a201d12efadef3534b8bed4d`, ROCm HIP `gfx1201`; `qwen4-and-llama.sha256` |
| Qwen4-35B-A3B IQ3_XXS (opt-in) | `~/docket-m7-models` | `qwen4-and-llama.sha256` |

## Start (experimental, scratch data only)

```
research/m8-nexus/start.sh up --data ~/docket-m8-scratch --sample --mail --web --actions --workspace
```

Do not paste a trailing `# comment` after a launcher command: interactive zsh passes it as arguments. That is how the
stray `#/` folder was created.

## Reproduction, run from the checkpoint worktree before committing

No model generation was used. Existing environments, voice models and build libraries were linked into the worktree
for the run and removed afterwards; Rust was built offline from the lockfiles.

| Check | Result |
|---|---|
| Daemon: unit, API, kernel (workspace, actions, supervisor) | 75 + 74 + 82 passed |
| Desktop and protocol | 172 + 33 passed |
| Voice runtime | 44 passed |
| Gateway | 188 run, 2 skipped, 0 failed |
| Browser adapter | 12 passed |
| Python unit, one process, all subfolders | 4,671 passed, 2 failed (the known two), 4 skipped |
| End to end: release build, real daemon, all applications, scripted model | passed |

The browser environment must be a real directory inside `app/browser/`. A link to one elsewhere fails, because the
sandbox hides the home folder; the first run here failed 3 adapter and 10 kernel tests for that reason.
