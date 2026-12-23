# Linux preview package (attempt, 2026-12-23)

Scope: package docketd + CLI/worker + egui desktop (`docket-app`) from a clean HEAD export, install it in a sandbox with no access to the checkout, and measure. No model or Ollama call was made (the isolated checks use a scripted stand-in for Ollama on a loopback port); the generation ledger was not touched by this work.

## Result
A tarball was built **offline** and installed and started in an isolated environment. It is a developer preview (Ubuntu 24.04 x86_64, Python 3.12 on the host), not a polished installer.

| Item | Measured |
|---|---|
| Package | `docket-dev-preview-0.1.0+<sha>-linux-x86_64.tar`: 609 MB (582 MB gzip); bin 29 MB (docketd 14 MB, docket-app 22 MB stripped), wheelhouse 553 MB (139 pinned CPU wheels, torch 2.14.0+cpu), no models |
| Installed size | 2.2 GB (private venv built from the bundled wheelhouse with `--no-index`) |
| Install time | 30-34 s (checksum verify + venv + pip, offline) |
| Start to worker up (docketd + worker, installed copy) | 1.1-1.2 s with warm disk cache; one cold-cache run took 62 s (first load of torch/docling files from disk) |
| Isolation | bubblewrap: read-only host, empty `/home`, `/tmp`, `/run`, `env -i`, new HOME and XDG dirs. The checkout, `.venv` and `~/.local/share/docket` are not visible (verified: `/home/pc` absent) |
| Checks passed | `docket config` (provider and data dir resolved from environment); daemon start; `/v1/status` (worker up, capabilities); `/v1/config`; `docket doctor`; real import of a text file (1 ingested); real ask task through `/v1/tasks` to terminal state `succeeded` (answer is the honest abstention because the stand-in model cannot answer; this proves the plumbing, not accuracy); daemon stopped with SIGTERM, worker and import helper exited, socket removed, 0 leftover processes |
| Desktop | `docket-desktop` launched against X (display :0, scratch data, sandboxed): window process stayed up, started the sibling `docketd` and a worker (up in 1.2 s). Not seen: pixels (no screenshot tool), human interaction, closing through the window |

Repeatable check: `packaging/verify/isolated-install-check.sh <package.tar>` (about 50 s). Build: `WITH_MODELS=0 OUT=... PIP=... LOCK=packaging/requirements-lock-cpu.txt WHEEL_SOURCE=<wheelhouse> packaging/build-dev-preview.sh` (see script header). The wheelhouse came from `pip wheel -r packaging/requirements-lock-cpu.txt` using the local pip cache and the PyTorch CPU index (no models; roughly 550 MB of wheels).

## External runtime dependencies (installed copy)
1. Ollama reachable at a configurable endpoint (`OLLAMA_HOST` / `DOCKET_INFERENCE_HOST` / provider settings); models `qwen3:14b`, `qwen3-embedding:0.6b`. Not bundled, no Docker.
2. Python 3.12 with `venv` (system package `python3.12`, `python3.12-venv`) at install time only; the installed copy runs from its own venv.
3. glibc only for `docketd` (ldd: libc, libm, libgcc_s). `docket-app` links the same three and loads X11/xkbcommon/EGL/GL at run time (`install.sh` prints the apt names that are missing).
4. Python wheels pull system libs: libGL, libX11, libxcb, libSM/ICE, libXext, glib, libstdc++, libz, libuuid (opencv/torch). No unresolved library on this host.
5. Optional: LibreOffice (legacy Office, rtf); Docling and OCR model caches (not in this package, see blockers).

## Historical path dependencies
Removed or confirmed absent:
- Scan of the installed tree (scripts, launchers, config, `.pth`, site-packages text files): **no** `/home/pc`, `Local_Agent` or `Rajdeep_Dev`. No `.pth` pointing at a checkout; no editable install; no link into the shared venv; the package is built from `git archive HEAD` plus a wheelhouse, so no worktree content or shared environment enters it.
- Rust: `docketd` and `docket-app` have no absolute path defaults. Socket default `$XDG_RUNTIME_DIR/docket/docketd.sock` (the desktop app defaults to `/tmp` when XDG is unset), data from `DOCKET_DATA_DIR`, daemon found via `DOCKETD_BIN`, next to the executable, then PATH, worker via `DOCKET_WORKER_CMD` (default `docket worker`, resolved on PATH).
- This change: launchers (`docket`, `docket-desktop`, new headless `docket-daemon`) now find the prefix from their own path instead of baking the install prefix in; `build-dev-preview.sh` gained `WITH_MODELS=0`, honours `CARGO_TARGET_DIR`, and its clean-tree check covers only files that enter the package (it had refused a build because of unrelated uncommitted files); `install.sh` copes with a package that has no OCR models.

Remaining in the repository (not in the package): `tooling/link-resources.sh` and `make-venv.sh` default `../Local_Agent` (overridable; `make-venv.sh` uses it as a refusal rule); `services/document-worker/.venv` and `.venv-worker`, and the voice links, still point into the historical checkout (development only; the package does not use them); `tooling/alpha/README.md`, test strings and recorded logs mention `/home/pc` as data.
Remaining in the installed copy: the venv has the install prefix in its script shebangs and `pyvenv.cfg`, so moving the folder after install breaks the Python entry points (reinstall instead; the launchers themselves are relocatable). The package carries no dependency on the build machine's path.

## Defects and gaps found
- **SIGTERM on `docket-app` orphans `docketd` and the worker** (they keep running; a normal window close runs `Drop for Backend` and stops a daemon the app launched). Needs signal handling in `apps/desktop-legacy/src/backend.rs` (not edited: out of scope for this task).
- Embedding tokenizer: with no network and no Hugging Face cache the importer tries `huggingface.co`, fails, and falls back to the character heuristic (a warning); chunk sizes differ from the model tokenizer. Bundle the tokenizer files or set `DOCKET_EMBED_TOKENIZER=heuristic` knowingly.
- A `Preset 'granite_vision_v4' already registered` message is printed by Docling at import (harmless noise).
- Manifest `commit` in a package built from an exported snapshot is the snapshot's commit, not this repository's; build from a real checkout for a traceable id.

## Jan packaging, ideas worth borrowing (shallow clone, read only, nothing run)
1. Private tool runtime shipped with the app: `tauri.linux.conf.json` lists `externalBin: resources/bin/uv` and `resources/bin/lib*.so*`, so the app brings its own Python tool installer and native libs instead of assuming host ones. Docket could ship `uv` (and optionally a standalone Python 3.12) to remove the host `python3.12-venv` requirement.
2. Versioned, per-user runtime assets discovered at first launch: engines live under `<data>/llamacpp/backends/<build>/<variant>/`, chosen by hardware, so a new build never overwrites a working one. Same layout would suit Docket's Docling/OCR/tokenizer caches (`<data>/models/<name>-<rev>`), downloaded or imported on first use instead of baked into the installer.
3. Structured load diagnostics: a failed engine load returns the request, the detected backends and the worker log tail. Docket's first-launch check could return the same bundle (missing system libs, Ollama reachability, model list) instead of a generic failure.
4. Bundler targets deb + AppImage from one config, with a `flatpak/` manifest next to it; the Tauri app (`apps/desktop/src-tauri`) could reuse this, but it is a separate workspace and was not built here.
5. Resources are declared as explicit globs, so the installer content is auditable; Docket's `MANIFEST.json` and `SHA256SUMS` already do this, and a CI check that the manifest contains no absolute path would lock in today's result.

## Release blockers for a preview package
1. Docling layout/table models, OCR models and the Qwen3 tokenizer are not bundled by this build (`WITH_MODELS=0`; the full build needs `~/.cache/huggingface` and the RapidOCR models, which were not copied). PDF import offline is therefore unverified here; the earlier preview recipe ships them.
2. 2.2 GB installed, 609 MB package: acceptable for a preview, large for a general release (CPU torch dominates). No .deb/AppImage (no appimagetool; a .deb that builds the venv in postinst was judged not cheap).
3. Orphaned daemon after SIGTERM (above); desktop window not exercised by a human or closed via the window in this check.
4. The Tauri desktop (`docket-kivon`) and voice runtime are not in the package (separate workspaces, voice needs native libs and models).
5. Host needs Python 3.12 + venv; Ubuntu 24.04 only. No signing, no update path, no menu entry (`docket install-launcher` exists, untested here).
6. `docket doctor` in a clean environment warns about terminal/display (expected headless).
