# Linux distribution: complete package, lifecycle, uninstall (2026-12-23)

No model, Ollama or generation call was made (a scripted stand-in model server on loopback; the generation ledger was not touched).
Windows and macOS: unverified, not attempted. Package built from commit `b8f6c72e5160` (scripts after it only change check wording).

## What the package now contains
| Part | Content |
|---|---|
| Renaissance desktop | `docket-kivon` (Tauri 2 + React, `apps/desktop`) built offline: `npm ci --offline`, `npm run build`, `cargo build --release --locked --offline`. 7.4 MB. Product decision: docs call the Tauri/React window the Renaissance app; the egui `apps/desktop-legacy` is the fallback (`--ui web` vs default in the old launcher) |
| Service | `docketd` 11.8 MB, private Python 3.12 venv built from the bundled CPU wheelhouse (139 pinned wheels, torch 2.14.0+cpu) |
| egui fallback | `docket-app` 18.6 MB, launcher `docket-desktop-egui` |
| Voice runtime | `docket-voice-rd` 2.4 MB + launcher `docket-voice` + `share/kivon.toml` (assistant name, wake names). Needs what is NOT shipped (below) |
| Launchers | `docket-desktop` (supervisor), `docket-desktop-egui`, `docket-daemon` (headless), `docket` (CLI), `docket-stop`, `docket-voice`, `docket-uninstall`; one sourced `lib/docket-env.sh`; the prefix is found from the launcher's own location, nothing baked at install |
| Config | `share/kernel-settings.json` (the settings the kernel was qualified with, exported unless the user already set them) |
| Docs | README-INSTALL.md, KNOWN-LIMITATIONS.md, `docs/INFERENCE-CONFIG.md` (local and remote model server), `docs/SIGNING-UPDATE-ARCHITECTURE.md` (design only, no certificates, nothing signed) |
| Licences | `licenses/LICENSE`, `THIRD_PARTY_LICENSES.md` (Rust crates of all three binary graphs from `cargo metadata`, all Python wheels from their METADATA, system libraries, what is deliberately not bundled), `rust-crates.tsv`, NOTICE of computer-control, egui third-party notices |

Not included: language models (Ollama), speech models, ONNX Runtime, Docling/OCR model caches (`WITH_MODELS=0`), LibreOffice, GTK/WebKitGTK (system libraries: `libwebkit2gtk-4.1-0`, `libgtk-3-0t64`), the browser/visual/computer-control workers (separate, off by default), Obscura.

Licences of bundled binaries: Docket Apache-2.0. Rust dependencies are MIT / Apache-2.0 / Unicode / ISC / Zlib / BSD / MPL-2.0 / CDLA-Permissive-2.0 family; `self_cell` is `Apache-2.0 OR GPL-2.0-only` (taken under Apache-2.0); fonts OFL-1.1 and Ubuntu-font-1.0 (egui fallback). No GPL/AGPL/LGPL wheel in the Python set; torch is BSD-style with bundled third-party notices. Dynamically linked from the distribution, not redistributed: GTK3/WebKitGTK (LGPL-2.1+), libasound (LGPL-2.1+), speexdsp and webrtc-audio-processing (BSD-3-Clause). Speech model weights are not bundled; some of the models studied for voice have restrictive or unchecked licences (`services/voice/REUSE_AUDIT.md`), which is the reason none are redistributed.

## Size (honest)
| | This package | Previous (609 MB / 2.2 GB) |
|---|---|---|
| Archive (.tar) | 620 MB (588 MB with gzip -1) | 609 MB |
| Unpacked | 592 MB (wheelhouse 553 MB, binaries 39 MB) | |
| Installed | 2.2 GB (venv 2.2 GB) | 2.2 GB |
Growth is the Tauri window, voice runtime, docs and licences (about +11 MB). CPU torch still dominates.

## Changes made (commits 73bb92f .. 01a9d9a, local, unpushed)
1. **Lifecycle** (`crates/docket-proto/src/lifecycle.rs`, used by `apps/desktop-legacy`): a daemon the app starts runs in its own process group and is registered for shutdown; SIGTERM/SIGINT/SIGHUP (self-pipe handler thread, nothing unsafe in signal context) and window close run the same stop: SIGTERM to the daemon, 5 s grace, then the whole group TERM/KILL; exit status 128+signal. `DOCKET_SHARED_DAEMON=1` starts the daemon for the session and leaves it. A pre-existing daemon is never touched. Tests: `owned_daemon_and_its_helpers_are_stopped_and_a_shared_one_is_left`, `shared_request_is_explicit` (docket-proto 42 total, docket-app 174+40 pass).
   Tauri window: it never started the daemon (the service starts the window to hand it the private approval channel), so the supervisor is `docket-desktop`: traps TERM/INT/HUP, stops the service it started (group sweep), closes only windows it opened when the service stays (shared or pre-existing).
   Finding: the document worker runs in its own process group (`worker.rs`), so a group sweep does not reach it; it ends because the daemon stops it on SIGTERM, and in the hard-kill case because its pipe closes (checked: SIGKILL of the service, worker gone within 6 s).
2. **First-launch diagnostics**: `docket doctor` now adds Python/venv and required packages, document-analysis models, LibreOffice (optional), desktop window libraries, audio devices (names only, opens nothing), voice runtime and speech models (optional); `docket doctor --brief` prints only WARN/BLOCK. Existing checks already cover the model server address (local or flagged remote), required models and index state. The desktop launcher runs `--brief` first, prints it, saves `~/.local/state/docket/startup-diagnostics.txt`, notifies when something blocks. New code `interfaces/cli/environment_checks.py` (outside `services/`), 8 tests; doctor/make-venv/link tests 26+ pass.
3. **Historical paths removed**: `link-resources.sh` and `make-venv.sh` no longer default to `../Local_Agent` (`DOCKET_RESOURCE_ROOT` has no default; test added); voice runtime `root()` and the ledger path no longer compile in the build machine's path (release builds use `<prefix>/voice`; debug keeps the in-tree default); `build.rs` accepts `DOCKET_VOICE_SYSROOT`; two eval scripts and a browser-worker test use relative/HOME paths; binaries compiled with `--remap-path-prefix` (0 occurrences of `/home/pc` in all four). Left, harmless: historical logs and reports under `docs/`, `evals/` result files, `services/voice/results`.
4. **Movable install**: console scripts are rewritten (`relocate-venv.py`, both shebang forms; `activate*` removed, `pyvenv.cfg` `command =` line removed); launchers use `python -m docket`. Verified by moving the install folder.
5. **Uninstall** (`docket-uninstall`): removes the install folder and menu entry only; Docket's data (library, kernel records, state) only with `--remove-data --confirm-delete-my-data` after listing it; `--dry-run`; refuses a folder that lacks MANIFEST.json, venv and docketd; refuses while processes of the install run. Original documents are never touched.
6. **Build**: `build-dev-preview.sh` builds from `git archive HEAD` (concurrent edits cannot enter; recorded commit is what was built), builds docketd/egui, Tauri window, voice runtime (needs `VOICE_SYSROOT`), strips and remaps paths, writes the licence inventory.

## Isolated install, launch and shutdown (`packaging/verify/isolated-install-check.sh`, 46 PASS, 0 FAIL, about 70 s)
Sandbox: bubblewrap, read-only host, empty /home /tmp /run, scrubbed env, **own network namespace (loopback only; verified no route out)**, new HOME/XDG, `--unshare-pid`; the checkout and venvs are not visible. Real: install, the three Rust programs, the Python worker, real import, real task through the service, real Renaissance window (WebKitGTK) and egui window on a private Xvfb `:99` (the vendored Xvfb; never the host display), real signals. Simulated: the model server (scripted stand-in; its replies are not answers), the human (input is synthetic XTEST through `xdrive.py`), audio (none).
- Install into a path with a space: 28.6 s offline, 2.2 GB; menu entry; folder moved afterwards; `docket config` and console scripts work.
- Doctor: no BLOCK with the stand-in up; BLOCK naming `http://127.0.0.1:18999` and the fix when down (exit 1); a remote host refused without `DOCKET_ALLOW_REMOTE_INFERENCE`; missing PDF models and speech models reported with fixes.
- Headless: service answering, worker up 0.9 s, import, ask task `succeeded`; SIGTERM exits in 0.3 s, 0 processes left, socket removed; SIGKILL of the service ends the worker.
- Renaissance: window visible 0.2 s after launch (service answering, worker on demand); a question typed into the window reached the service and the stand-in (`POST /api/chat qwen3:14b`); the reply shown is the honest "I couldn't work out what you meant, so I did nothing" because the stand-in is not a model; SIGTERM to the launcher: exits in 0.8 s, 0 leftover processes, socket and window gone.
- Shared session: service survives the launcher's SIGTERM, this launcher's window is closed, `docket-stop` ends it (0 left). Pre-existing service: left running, window closed.
- egui fallback: window up, started its own service, SIGTERM to `docket-app` exits in 0.3 s with 0 leftovers.
- Uninstall: dry run; `--remove-data` without confirm removes nothing (exit 2); refuses a foreign folder; confirmed removal deleted installation and data (on a decoy installation, not a 30 s rebuild); default uninstall kept the data and removed the stale menu entry.
Screenshots: `research/qualification/2026-12-23-1726/product/package-launch/` (`01-renaissance-window-start.png`, `02-renaissance-question-through-window.png`, `03-egui-fallback-window.png`, `isolated-check-output.txt`).

## Install requirements and launch
`python3.12` + `python3.12-venv` (install time), `libwebkit2gtk-4.1-0 libgtk-3-0t64`, a model server (Ollama with `qwen3:14b`, `qwen3-embedding:0.6b`, or per `docs/INFERENCE-CONFIG.md`). `./install.sh [PREFIX] [--menu]`; `PREFIX/bin/docket doctor`; `PREFIX/bin/docket-desktop`. Build: `OUT=... PIP=... WHEEL_SOURCE=<wheelhouse> LOCK=packaging/requirements-lock-cpu.txt CARGO_TARGET_DIR=<scratch> WITH_MODELS=0 VOICE_SYSROOT=<dir with usr/> NAME_PREFIX=docket-linux packaging/build-dev-preview.sh`.

## Blockers and unverified
1. Docling layout/table models and RapidOCR models are not bundled (`WITH_MODELS=0`; sources not copied): PDF import offline is unverified for this package.
2. Voice: only the binary and launcher ship. Speech models, ONNX Runtime (`ORT_DYLIB_PATH`) and `libasound2t64 libspeexdsp1 libwebrtc-audio-processing1` are the user's to supply. Not run in the sandbox (no models); no human has used it at a microphone. Building it needs the unpacked dev files in `VOICE_SYSROOT` (here: the historical `voice-rd/build/sysroot`; that is a build input outside the package, not an install dependency; the repo does not yet carry a way to recreate it offline).
3. The approval dialog (native GTK confirmation) was not exercised in the package; computer control, browser, visual and Obscura components are not packaged.
4. Kernel model connection is loopback-only by design: a remote `OLLAMA_HOST` applies to the document worker, not the kernel planner (documented).
5. Needs host Python 3.12 + venv; Ubuntu 24.04 only; no .deb/AppImage; unsigned, no update path (design doc only); 2.2 GB installed.
6. Moving the install folder leaves a menu entry (written with `--menu`) pointing at the old path; `docket-uninstall` cleans it. Rerun nothing; recreate by reinstalling.
7. The embedded stand-in cannot test answer quality; this report makes no accuracy claim. A person has not used the window.
8. Concurrent work in the tree (query, tables, kernel files) was left alone; the one file touched near those areas is `services/document-worker/src/docket/interfaces/cli/main.py` (doctor command only).
