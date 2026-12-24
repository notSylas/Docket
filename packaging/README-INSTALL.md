# Docket for Linux: installation (internal preview)

Ubuntu 24.04 x86_64. Not a public release; unsigned (see docs/SIGNING-UPDATE-ARCHITECTURE.md).

## What is in the package
- **Docket desktop** (`docket-desktop`): the Renaissance window (Tauri + React, `docket-kivon`) on the agent kernel, with the local service
  (`docketd`) and the document worker. `docket-desktop-egui` is the earlier egui window, kept as a fallback.
- **Command line** (`docket`): `doctor`, `config`, `import-run`, `query` and the rest of the Python CLI. **Headless service**: `docket-daemon`.
- **Voice runtime** (`docket-voice-rd`, launcher `docket-voice`): optional; needs models and libraries this package does not ship (below).
- `docket-uninstall`, `docs/`, `licenses/`.
- Not included: language models (Ollama), speech models, Docling/OCR model caches, LibreOffice. Windows and macOS are not supported.

## What you need on the machine
- `python3.12` and `python3.12-venv` (install time only; the installed copy runs from its own private environment).
- Desktop window libraries: `sudo apt install libwebkit2gtk-4.1-0 libgtk-3-0t64` (the installer lists anything else that is missing).
- A **model server**: local Ollama with `qwen3:14b` and `qwen3-embedding:0.6b`, or another provider. See `docs/INFERENCE-CONFIG.md`.
- Optional: LibreOffice (`soffice`) for .rtf and legacy .doc/.xls/.ppt.

## Install (no sudo, no network)
```
tar -xf docket-*.tar && cd docket-*/
./install.sh [--prefix PREFIX] [--menu] [--link-bin] [--with-obscura FILE]
# default PREFIX ~/.local/opt/docket-preview; --menu adds an application-menu entry; --link-bin links the commands into ~/.local/bin
PREFIX/bin/docket doctor             # checks the setup; changes nothing
PREFIX/bin/docket-desktop            # starts the service and the window
```
The folder can be moved or renamed after installation. The installer touches nothing outside PREFIX except the menu entry and command links you ask for; both are listed in PREFIX/INSTALL-RECORD
and are the only things the uninstaller removes outside PREFIX.

## Model server (provider)
Default `http://127.0.0.1:11434` (local Ollama; no model is bundled). Change it for good with `PREFIX/bin/docket-provider set-endpoint URL`
(`show`, `set-model gen|embed NAME`, `set-provider`, `allow-remote on|off`, `reset`); the settings live in `~/.config/docket/provider.env`
and an environment variable always wins. See `docs/INFERENCE-CONFIG.md`.

## Optional page reader (Obscura)
Not in this package (separate 45 MB archive). `PREFIX/bin/docket-obscura install FILE`, then `docket-obscura enable`. See `docs/OBSCURA.md`.

## Start-up checks
`docket-desktop` runs `docket doctor --brief` first, prints anything that needs attention, keeps a copy in
`~/.local/state/docket/startup-diagnostics.txt`, and shows a desktop notice if something blocks. `DOCKET_SKIP_DOCTOR=1` skips it.

## Stopping and what is left running
Closing the window, or SIGTERM / SIGINT / SIGHUP to `docket-desktop`, stops the service and the worker that this launcher started,
and everything in their process group. If the launcher is killed outright (SIGKILL, crash) or the service dies, a small guard process
(`lib/docket-reaper.py`) ends the service and everything that descended from it (worker, window) within about a second and removes the socket.
`DOCKET_NO_WINDOW=1 docket-desktop` runs the same supervised session without a window. A service that was already running is never stopped. For a session shared by several windows or
the voice companion, start with `DOCKET_SHARED_DAEMON=1`: the service then stays running after the window closes; stop it with `PREFIX/bin/docket-stop`.

## Data
Library: `~/.local/share/docket` (`DOCKET_DATA_DIR`); conversations and memory under its `kernel/`; logs and diagnostics in `~/.local/state/docket`.
Removal never touches them unless you ask (below).

## Remove
```
PREFIX/bin/docket-uninstall                                   # program files only; your data is kept
PREFIX/bin/docket-uninstall --remove-data --confirm-delete-my-data    # also deletes Docket's own data (listed first)
```
`--dry-run` shows what would happen. Your original documents are never touched.

## Voice (optional, not shipped complete)
The package contains the voice program and its launcher. It does not contain speech models or ONNX Runtime. To use it you need:
`sudo apt install libasound2t64 libspeexdsp1 libwebrtc-audio-processing1`; speech models (voice activity `silero_vad.onnx` and a recognizer
such as whisper or parakeet) under `PREFIX/voice/models` (or `VOICE_RD_ROOT`); and `ORT_DYLIB_PATH` pointing at `libonnxruntime.so`. Then start the
desktop and run `PREFIX/bin/docket-voice`. `docket doctor` reports each missing piece. Voice has not been verified with a person at a microphone.

## Document-analysis models
PDF layout/table models (Docling) and OCR models are not in this package. Without them a PDF import fails; text, Office and spreadsheets work.
On a machine with network access that failed PDF import first tries to download the OCR models (about 30 MB) from `www.modelscope.cn`
into the private environment; document contents are not sent.
Place a Hugging Face cache with `models--docling-project--docling-layout-heron` and `models--docling-project--docling-models` under `PREFIX/models/hf/hub`
(or set `HF_HOME`). The embedding tokenizer falls back to a character heuristic when its files are absent (chunk sizes then differ slightly).
