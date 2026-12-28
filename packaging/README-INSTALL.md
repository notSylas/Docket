# Docket for Linux: installation (internal preview)

Ubuntu 24.04 x86_64. Not a public release; unsigned (see docs/SIGNING-UPDATE-ARCHITECTURE.md). Recommended (not measured
minimums): 16 GB of memory or more, a graphics card with 12 GB for comfortable speed, and about 30 GB of free disk.

## What works right after installation
| Feature | Right after install | What it needs |
|---|---|---|
| Text, Markdown, CSV, Word, Excel, PowerPoint import; questions; desktop | works | a model server (Ollama with the two models) |
| PDF import | **does not work** | `docket models install --profile documents` |
| Scanned-PDF (OCR) import | **does not work** | the same command |
| Voice | **does not work** | `docket models install --profile voice --from DIR` and three system libraries |

## What is in the package
- **Docket desktop** (`docket-desktop`): the Renaissance window (Tauri + React, `docket-kivon`) on the agent kernel, with the local service
  (`docketd`) and the document worker. `docket-desktop-egui` is the earlier egui window, kept as a fallback.
- **Command line** (`docket`): `doctor`, `config`, `import-run`, `query` and the rest of the Python CLI. `docket chat` is a
  terminal conversation with the running service (`docket-cli`, a native program). **Headless service**: `docket-daemon`.
- **Voice runtime** (`docket-voice-rd`, launcher `docket-voice`): optional; needs models and libraries this package does not ship (below).
- `docket-uninstall`, `docs/`, `licenses/`.
- Not included: language models (Ollama), speech models and speech engines, Docling/OCR models, LibreOffice. Windows and macOS are not supported.

## What you need on the machine
- `python3.12` and `python3.12-venv` (install time only; the installed copy runs from its own private environment).
- Desktop window libraries: `sudo apt install libwebkit2gtk-4.1-0 libgtk-3-0t64` (the installer lists anything else that is missing).
- A **model server**: local Ollama with `qwen3.5:9b-q4_K_M` and `qwen3-embedding:0.6b`, or another provider. See `docs/INFERENCE-CONFIG.md`.
- Optional, for encryption: `sudo apt install python3-secretstorage` and a running desktop keyring.
- Optional: LibreOffice (`soffice`) for .rtf and legacy .doc/.xls/.ppt.

## Install (no sudo, no network)
```
tar -xf docket-*.tar && cd docket-*/
./install.sh [--prefix PREFIX] [--menu] [--link-bin] [--with-obscura FILE]
# default PREFIX ~/.local/opt/docket-preview; --menu adds an application-menu entry; --link-bin links the commands into ~/.local/bin
PREFIX/bin/docket doctor             # checks the setup; changes nothing
PREFIX/bin/docket models list        # which features work now and what is missing
PREFIX/bin/docket-desktop            # starts the service and the window
```
The folder can be moved or renamed after installation. The installer touches nothing outside PREFIX except the menu entry and command links you ask for; both are listed in PREFIX/INSTALL-RECORD
and are the only things the uninstaller removes outside PREFIX.

## Encrypting conversations and memory (optional)
```
PREFIX/bin/docket-provider encrypt on      # takes effect at the next start, and stays on once used
PREFIX/bin/docket-record-key --export      # keep this recovery copy somewhere safe, away from the computer
PREFIX/bin/docket-record-key --import      # on a new computer, after restoring a backup
```
This seals conversations, memory, reminders, tasks and action records with a key in your desktop keyring. **Without the key
they cannot be opened again.** Your documents and their index are not encrypted by it; use disk encryption for those.

## Removing it
`PREFIX/bin/docket-uninstall` removes the program and keeps your data. With `--remove-data --confirm-delete-my-data` it also
deletes your library and settings and the Gmail sign-in saved in your keyring. To withdraw Google's permission as well, choose
Disconnect in the app before removing it, or use myaccount.google.com/connections.

## Internet lookup
Not included in this package: the switch in Settings answers that it is not available, and nothing is sent.

## Upgrading
Unpack the new package and install it into a **new** folder with the same `--menu` and `--link-bin` options; the menu entry and
command links move to it. The old folder stays until you run its `docket-uninstall`. The library is shared: before upgrading it,
a checked copy of the database is kept in `schema-backups/` inside the library for 14 days, and `docket backup` saves everything.
An install that stops half way can simply be run again.

## Model server (provider)
Default `http://127.0.0.1:11434` (local Ollama; no model is bundled). Change it for good with `PREFIX/bin/docket-provider set-endpoint URL`
(`show`, `set-model gen|embed NAME`, `set-provider`, `allow-remote on|off`, `reset`); the settings live in `~/.config/docket/provider.env`
and an environment variable always wins. See `docs/INFERENCE-CONFIG.md`.

## Who answers questions
The service answers document questions itself (Rust), and no Python worker runs until something needs it (importing
documents does). To go back to the Python path, set `DOCKET_QUERY_EXECUTION=python` (in the environment or `provider.env`).
Stop a running service (`docket-stop`) before switching.

## Core profile (documents only)
`DOCKET_PROFILE=core` (in the environment, or as a line in `~/.config/docket/provider.env`) is the configuration for the
core intelligence scope. Document import, questions, citations and conversations stay; these are disabled whatever else
is set:

| Capability | Under `core` |
|---|---|
| Voice | `docket-voice` refuses to start; the desktop is given no way to launch it |
| Browser, page reading, pictures of test applications | the service starts without them: no browser tools exist |
| Computer control | no backend: the routes answer "off" and `computer.act` is never offered |

The default is `full`, in which each of these is still opt-in. Any other value stops the launcher. Stop a running service
(`docket-stop`) before switching: it keeps what it was started with. The profile is applied by the launchers; `docketd` or
`docket-voice-rd` run directly do not read it. Mail, workspace and action settings are not affected.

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
`--dry-run` shows what would happen. Your original documents are never touched, and if the library folder also holds other files
they are kept. The keyring key is not removed.

## Models: `docket models`
The package carries no model weights and no speech engines. `docket models` reuses copies already on the computer, shows the
size of anything it would download and asks first, resumes interrupted downloads and checks every file's SHA-256. Offline
installation, folders, licences and the machine-readable output are described in `docs/MODELS.md`.

## Document-analysis models
```
PREFIX/bin/docket models install --profile documents               # reuse local copies, else download after you confirm
PREFIX/bin/docket models install --profile documents --from DIR    # offline
PREFIX/bin/docket models verify --profile documents
```
About 530 MB (layout and table structure from huggingface.co) and 32 MB (OCR from www.modelscope.cn), under their own
licences. Text, Office and spreadsheet files do not need them.

| Installed | What a PDF import does |
|---|---|
| no layout/table models | every PDF fails, with a message naming this file |
| layout/table models, no OCR models | a PDF whose pages carry their own text is read; a scanned or mixed PDF fails, with a message naming this file |
| all of them | text and scanned PDFs are read |

Restart Docket afterwards. Without the optional embedding tokenizer (`--optional`) chunk sizes are estimated from characters.

## Voice (optional)
The package contains the voice program, its launcher and its helper scripts. It contains no speech models and no speech
engines. To use it:
```
sudo apt install libasound2t64 libspeexdsp1 libwebrtc-audio-processing1
PREFIX/bin/docket models install --profile voice --from DIR
```
`DIR` holds the speech models (voice activity, turn detection, Parakeet recogniser, Pocket voice) and the Python speech
packages as wheels or an installed `site-packages`. The turn-detection, voice and speech-engine pieces can also be downloaded
(omit `--from`); the voice-activity model has no recorded download address and the recogniser is published only as an archive,
so those two must come from `DIR`. Then start the desktop and run `PREFIX/bin/docket-voice`. `docket doctor` reports each
missing piece. Voice has not been verified with a person at a microphone.
