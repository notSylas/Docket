# Q9 - Linux preview package, lifecycle and isolated install (2026-12-24)

Zero model generations (scripted stand-in model server on loopback; ledger still 709 lines). Nothing pushed, nothing installed system-wide,
the user's real `~/.local/share/docket`, `~/.config`, `~/.local/state` were not touched. Branch recovery/intelligence-2026-12-24.

## What was found already present (not redone)
`packaging/` already had the Dec-23 build/install/uninstall scripts, launchers, doctor (first-launch diagnostics: model server and address,
required models, disk, Python deps, display/window libraries, audio, voice, document models), a bubblewrap isolated check and the pinned CPU
wheelhouse recipe. Hard-coded `/home/pc` paths: none remain in packaging, launchers, share or docs; the only `DOCKET_OCR_VENV` use is the
dev-only `services/visual-worker/ocr.sh` (not packaged).

## Changes (commits d62e219, b4032ed, 802495d; all under packaging/, no daemon or worker/app/voice source touched)
1. **Orphans.** Known gap: SIGKILL of the launcher left `docketd` (own session) running, because nothing can be trapped. New
   `launcher/docket-reaper.py` (stdlib guard, started by `docket-desktop` for a service it owns, in its own session): records the service's
   descendants (worker, window, helpers; the worker has its own process group so a group signal misses it), and when the launcher OR the
   service dies it TERMs, then KILLs, the recorded processes and the service's group (start-time checked against pid reuse), removes the socket
   and pid file, and exits. A negative control (reaper removed, launcher SIGKILLed) left `docketd` running; with it, nothing survives.
   `DOCKET_NO_WINDOW=1 docket-desktop` gives the same supervised session without a window (used by the tests; no display needed).
   No daemon change was needed (PDEATHSIG/pidfile glue was not added; the guard process covers launcher, service and worker).
2. **Provider configuration.** `docket-provider show|set-endpoint|set-provider|set-model|allow-remote|reset`; persistent file
   `~/.config/docket/provider.env` (0600), parsed by the launchers against an allow-list of names (never sourced; unknown names and PATH
   ignored), environment always wins; default endpoint `http://127.0.0.1:11434`; URLs with credentials, paths or non-http(s) are refused. No model bundled.
3. **Optional Obscura.** Not in the base package. `packaging/obscura/OBSCURA.lock` (pinned commit 0f93485, features, toolchain, V8 prebuilt note,
   reference hashes), `build-obscura.sh` (from `OBSCURA_SRC` checkout at the pinned commit, or `OBSCURA_REPO` url; checks the commit),
   `package-obscura.sh` (verifies `--version`, strips, tar.gz + SHA256SUMS), `docket-obscura install|enable|disable|status|remove`
   (checksum-verified; reading stays OFF until `enable`; needs bubblewrap), `docs/OBSCURA.md`. The upstream repository URL is not recorded
   anywhere in this repository, so rebuilding needs the user to supply it (blocker below).
4. **Install/removal.** Default prefix `~/.local/opt/docket-preview`, `--prefix`, `--menu`, `--link-bin` (commands into `~/.local/bin`, never
   replacing an existing one), `--with-obscura FILE`. Everything created outside the prefix is recorded in `INSTALL-RECORD`; `docket-uninstall` removes
   the prefix, the menu entry and only links that still point into the prefix; library, state and provider settings are kept unless
   `--remove-data --confirm-delete-my-data` (which now also lists and removes the config folder).
5. **Build hygiene.** Target folder remapped out of binaries (the first build leaked `/build-home/Desktop/Rajdeep_Dev/product-target-q9/...`
   via glutin build paths; caught by the new check, fixed, rebuilt). `make-voice-sysroot.sh` recreates the voice build sysroot from the three
   -dev debs (no root) and points link stubs at the system runtime libs (the first sysroot failed to link `-lasound`).

## Artifact (outside git: /home/pc/Desktop/Rajdeep_Dev/artifacts/docket-preview-2026-12-24/pkg/)
| File | Size | sha256 |
|---|---|---|
| docket-linux-0.1.0+802495d60851-linux-x86_64.tar | 620,328,960 B (592 MB unpacked; 2.3 GB installed, CPU torch dominates) | 49520f2809f01feae17e5a180a8e547ed140dca42326628321b50fd1aaa05faf |
| docket-obscura-0.1.0-dev-0f93485-linux-x86_64.tar.gz (optional) | 45,633,151 B | e0b85a48bc8615eb199d1095fdad833732d37693d372f68a051c1c3c4599395f |

Built from `git archive` of commit 802495d60851 (`WITH_MODELS=0`, CPU lock, 139 pinned wheels verified, voice runtime included). The
`commit` field inside MANIFEST.json says aba9d215 because it is read at the end of the build, after a concurrent agent committed; the sources are 802495d.
Contents: docketd, docket-kivon (Renaissance window, Tauri), docket-app (egui fallback), docket-voice-rd, wheelhouse, launchers, doctor,
uninstall, docs, licences. No model weights (Ollama models, Docling/OCR caches, speech models, ONNX Runtime) are bundled. Manifest and checksums: `q9/`.
The app is the one at HEAD at build time; Q8 and Q6 changes committed later require the final rebuild (same command, below).

## Isolated verification
`packaging/verify/lifecycle-check.sh PACKAGE.tar --obscura ARCHIVE` (scratch prefix with a space, scratch HOME/XDG/DOCKET_DATA_DIR/socket,
`env -i`, stand-in model server on a random loopback port): **49 PASS, 0 FAIL** (`q9/lifecycle-check.txt`). Install 30 s; service healthy 0.9 s after start;
real import of a fixture through the installed worker; scripted-model ask task `succeeded`, chat and embed calls reached the configured stand-in
endpoint; library written only under the scratch data dir; doctor blocks with an actionable fix when the endpoint is unreachable and reports no blocker when up;
provider file parsing; Obscura install/enable/disable (and off by default); uninstall removed the prefix, menu entry and own links, left a foreign
`~/.local/bin/docket-stop` and the data/config alone.

**Orphan test (kills with survivor detection by pid snapshot, scratch path in cmdline, and DOCKET_DATA_DIR in environ):**
| Event | Survivors | Time to none |
|---|---|---|
| SIGTERM to launcher | 0 | 0.6 s |
| SIGKILL to launcher (service+worker+reaper running) | 0 | 1.2 s |
| SIGKILL to the service | 0 (launcher exits itself) | 0.6 s |
| SIGKILL to launcher during a running ask task | 0 | 1.2 s |
| SIGKILL to headless `docket-daemon` (worker follows via closed pipe) | 0 | 2.5 s |
Sockets and pid file were removed in each case. Negative control without the guard: `docketd` survived.

Also re-ran the older bubblewrap check (`isolated-install-check.sh`, own network namespace with loopback only): 29 PASS, 0 FAIL, window phases
SKIPPED because no Xvfb exists on this machine (`q9/bwrap-isolated-check.txt`).

## Not verified / blockers
- Renaissance window and egui window were not launched in this pass (no Xvfb/display; the host display was deliberately not used). The earlier
  Dec-23 package run showed them; automated window verification of the current app belongs with Q8. Human verification: pending.
- Voice: binary and launcher ship; speech models, ONNX Runtime, and apt libs (`libasound2t64 libspeexdsp1 libwebrtc-audio-processing1`) are the user's; no microphone test.
- Obscura rebuild from source needs the upstream URL (not recorded in the repo) plus network for crates and the prebuilt V8 archive; the shipped archive is the
  Dec-23 binary (version string matches the lock; hash differs from an eventual rebuild). Not bit-reproducible; compare version and the Q7 checks.
- Docling/OCR models are not bundled (`WITH_MODELS=0`): PDF import offline needs them placed under `PREFIX/models/hf`.
- Pre-existing-daemon case: a window opened by a daemon that the launcher did not start is not covered by the guard (the launcher's own SIGTERM path closes it).
- Needs host `python3.12` + venv, Ubuntu 24.04 x86_64, `libwebkit2gtk-4.1-0 libgtk-3-0t64`; unsigned; no .deb/AppImage.
- Requests for other owners: none required. (Q8: re-run the lifecycle check after the final app commit. Q6: `packaging/launcher/docket-voice` is unchanged.)

## Commands
```
# build (from committed HEAD; scratch target; no downloads if the wheel source is local)
OUT=<dir> PIP=<pip> WHEEL_SOURCE=<wheel dir> LOCK=packaging/requirements-lock-cpu.txt CARGO_TARGET_DIR=<scratch> WITH_MODELS=0 \
  VOICE_SYSROOT=$(packaging/make-voice-sysroot.sh <dir>) NAME_PREFIX=docket-linux packaging/build-dev-preview.sh
# install / launch / uninstall
tar -xf docket-linux-0.1.0+802495d60851-linux-x86_64.tar && cd docket-linux-*/
./install.sh --menu --link-bin [--with-obscura ../docket-obscura-0.1.0-dev-0f93485-linux-x86_64.tar.gz]   # ~/.local/opt/docket-preview
~/.local/opt/docket-preview/bin/docket doctor
~/.local/opt/docket-preview/bin/docket-provider set-endpoint http://127.0.0.1:11434
~/.local/opt/docket-preview/bin/docket-desktop            # window; DOCKET_NO_WINDOW=1 for headless supervised
~/.local/opt/docket-preview/bin/docket-uninstall           # keeps data; add --remove-data --confirm-delete-my-data to delete it
# verify (scratch only)
packaging/verify/lifecycle-check.sh docket-linux-*.tar --obscura docket-obscura-*.tar.gz
```
