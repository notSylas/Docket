# Developing Docket

Linux is the only verified platform.

## Dependency manifest

| Need | Declared in | Notes |
|---|---|---|
| Rust (checked with 1.98) | `Cargo.toml` and `Cargo.lock` (service, protocol, egui) | build with `--locked` |
| Tauri window | `apps/desktop/src-tauri/Cargo.toml` and lock | its own workspace |
| Voice runtime | `services/voice/runtime/Cargo.toml` and lock | its own workspace; needs `services/voice/build/sysroot` |
| Node (checked with 24) | `apps/desktop/package.json` and lock | `npm ci` in `apps/desktop` |
| Python 3.12+ | `services/document-worker/pyproject.toml` | exact sets for releases are in `packaging/` |
| System | WebKitGTK 4.1, GTK 3, bubblewrap, curl | plus the libraries in `.github/workflows/ci.yml` |
| Models | Ollama `qwen3:14b`, `qwen3-embedding:0.6b` | Qwen4 and speech models are optional |

There are three Cargo workspaces on purpose. The Tauri lock and the service lock share many crates at different versions, and merging them would change what is resolved; the voice runtime also needs native development files the other builds do not. There is one JavaScript package, so there is no root `package.json` and no `packages/` folder.

## Environments and models

Nothing below is in Git. A fresh clone has to provide each one, or point at an existing copy.

| Location | Used by | How to provide it |
|---|---|---|
| `services/document-worker/.venv` | tests, `docket`, OCR | `python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"` |
| `services/document-worker/.venv-worker`, or `DOCKET_WORKER_PYTHON` | the launched service | `pip install -e ".[semantic-experiment]"` into its own environment |
| `apps/desktop/node_modules` | web window | `npm ci` |
| `services/browser-worker/.venv` | browser worker | see its `README.md`; must be a real folder inside the worker |
| `services/visual-worker/vendor` | private display | `../Docket-Research/research/m91-spectra-completion/DISPLAY_FEASIBILITY.md` |
| `services/voice/.venv*`, `models`, `build` | voice | `services/voice/README.md` |
| `~/docket-m7-models`, `~/docket-m7-llama` (`QWEN4_DIR`, `LLAMA_SERVER`) | `--qwen4` | existing downloads |

An environment installed with `pip install -e` from another checkout imports that checkout's code unless `PYTHONPATH` says otherwise. The launchers and the `Makefile` set it, and `make origin` fails if code loads from elsewhere. Run Python tests through `make`, or set `PYTHONPATH=services/document-worker/src:tooling/alpha`.

## Where data lives

None of it is in the repository, and nothing here moves it.

| Data | Location |
|---|---|
| Your library (index, evidence store, stored originals, feedback) | `~/.local/share/docket` (`DOCKET_DATA_DIR`) |
| Demo and product scratch libraries | `~/docket-demo`, `~/docket-product` (`--data`) |
| Service state: conversations, memory, reminders, tasks, action records, sockets, logs | `<data>/.kernel/` |
| Encryption key (`--encrypt`) | desktop keyring |
| OAuth client file and tokens | outside the repository and the data folder, by rule |
| Model-server logs and request ledger | `$XDG_RUNTIME_DIR/docket-qwen4` |
| Model calls made with no ledger named | `research/ledgers/docket-generations.jsonl` (tracked; the earlier `research/inference-ledger.jsonl` is history and is never written) |

## Commands

```bash
make doctor
make build            # release service and apps, web page and Tauri window
make build-voice
make -j4 test
make lint
make dev ARGS="--demo --ui web"
make stop ARGS="--demo"
```

`./docket help` lists every launch option, including `--qwen4`, `--encrypt`, `--data` and `--no-app`. The egui window is the default; `--ui web` selects the Tauri window. The old `app/*.sh` commands still work and forward to `tooling/launch/`.

One Qwen4 server is shared per user: stopping a data folder that was started with `--qwen4` stops it for every session.

## Language guides

**Rust.** Unit tests sit beside the source; service tests are in `crates/docketd/tests/`, with scripted model and worker stand-ins. They reach other components through paths relative to the crate, so a move has to update them.

**Frontend.** `apps/desktop`: `npm test`, `npx tsc --noEmit`, `npm run build`. The approved design is carried verbatim in `src/theme/reference.css`; change `app.css`, not the reference. The window talks to the service only through `src/ipc/`.

**Python.** The package is `docket` under `services/document-worker/src`. Tests marked `gpu` or `integration` need Ollama; the required CI lane leaves them out.

## Testing

| Suite | Command |
|---|---|
| Service, protocol, egui | `make test-rust` |
| Engine | `make test-python` (about 15 minutes in one process) |
| Web window | `make test-web` |
| Voice | `make test-voice` |
| Browser, visual, gate, ledger | `make test-workers` |

No suite calls a model. Evaluations that do are under `evals/` and are run deliberately. Never read or run a sealed set.

## Release and packaging

`packaging/build-dev-preview.sh` builds the release binaries, a wheel of the document worker and the pinned wheelhouse from a clean tree; `packaging/install.sh` installs the result. It refuses to run while tracked files are modified. The Tauri window is not part of the package yet.

## Reproducing earlier results

Records under `research/` and `evals/` name the paths of their time (`backend/`, `app/`, `voice-rd/`) and are left as written. To reproduce one, check out the commit it names into a new worktree. For anything up to the 2026-12-20 consolidation, `59610c9` holds the old layout.
