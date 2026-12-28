# 03. Installation and user workflows

Written 2026-12-28 from branch `rust-app` (local tip `aff82e04`). Nothing was built, run, installed or tested to write it:
every statement about today comes from reading the files named beside it.

## 0. How to read this

| Label | Meaning |
|---|---|
| **Verified** | Read in the code, script or document named. Not executed for this write-up. |
| **Proposed** | A design for production. Nothing of it exists unless the text says so. |
| **Unverified** | Could not be confirmed. Check before relying on it. |

Contents: [1 Findings first](#1-findings-first) · [2 From source today](#2-today-run-from-a-fresh-clone) ·
[3 Packages today](#3-today-the-existing-package) · [4 Target installers](#4-production-installation-on-each-operating-system) ·
[5 User workflows](#5-user-workflows) · [6 Administrator rollout](#6-administrator-workflow-organisation-rollout) ·
[7 Data locations](#7-data-locations) · [8 Moving a library](#8-moving-a-library-between-machines-and-operating-systems) ·
[9 Release checklist](#9-release-acceptance-checklist) · [10 Unverified](#10-unverified-and-open-items) · [11 Sources](#11-external-sources)

## 1. Findings first

1. **GitHub is behind.** `origin/rust-app` is 16 commits behind the local `rust-app` (last pushed commit `62a7a448`,
   2026-12-26). A clone on another machine today does not get the current code. Push (with your approval) before you rely
   on cloning. **Verified** (`git rev-list --left-right --count origin/rust-app...rust-app` gave `0 16`).
2. **Only Linux can build or run it.** The Tauri window depends directly on `gtk` and `webkit2gtk`
   (`desktop/tauri/Cargo.toml`, not limited to Linux). The service and protocol use Unix sockets, `libc`, `openat2`,
   `renameat2`, `/proc`, `prctl` and `/usr/bin/bwrap` (`agent/daemon/src`, `agent/protocol/src`,
   `agent/intelligence/knowledge/src/pdf_helper.rs`). The Python writer lock uses `fcntl` (`core/writer_lock.py`). Windows
   and macOS are porting projects, not packaging tasks. **Verified**.
3. **Paths with spaces are not supported.** The service splits its worker command on spaces (`agent/daemon/src/config.rs`),
   and the source launcher refuses a checkout path with spaces (`scripts/launch/kernel.sh`). Both
   `C:\Program Files\...` and `~/Library/Application Support/...` contain spaces. Fix this first. **Verified**.
4. **macOS means Apple Silicon only, macOS 14 or later, with the current pins.** `torch 2.14.0` publishes only
   `macosx_14_0_arm64` for macOS and `lancedb 0.39.0` only `macosx_11_0_arm64` (checked on PyPI, 2026-12-28; pins in
   `packaging/requirements-lock.txt`). PyTorch ended Intel Mac builds after 2.2. **Verified**.
5. **A source install and a packaged install keep records in different folders** (`<library>/.kernel/records` against
   `<library>/kernel`). Restore does not move one to the other, so conversations, memory and reminders made from source are
   not expected to appear in a packaged copy. **Verified** from the code; the visible effect is **Unverified**.
6. **Watched source folders are stored as absolute paths.** Restore rewrites only paths under the library's `imports/` and
   `connectors/`. Folders added with `docket sources add` break after a move to another path, user or OS. **Verified**
   (`agent/python/src/docket/operations/backup.py`, `_rebase_paths`).
7. **No release engineering yet.** No installer UI, signing, auto-update or system-wide settings;
   `desktop/tauri/tauri.conf.json` has `"bundle": {"active": false}`. **Verified**.

## 2. Today: run from a fresh clone

Checked against `README.md`, `docs/development/DEVELOPMENT.md`, `scripts/launch/` and `Makefile`.

### 2.1 The machine

- Ubuntu 24.04, Intel/AMD 64-bit. No other system is verified.
- Recommended, not measured: 16 GB memory or more, a graphics card with 12 GB, about 40 GB free disk. The development
  checkout's `target/` folder alone had grown to 47 GB after long use.
- Internet access for the setup steps only.

```mermaid
flowchart TD
  A["Install system packages"] --> B["Install Rust, Node and Ollama"]
  B --> C["Pull the two models"]
  C --> D["Clone the repository"]
  D --> E["Fetch Rust and web dependencies"]
  E --> F["Create the Python environment"]
  F --> G["Run the setup check"]
  G --> H["Start on a scratch library"]
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
  class A,B,C,D,E,F,G,H card
```

### 2.2 Step by step

1. System packages:

   ```bash
   sudo apt install build-essential curl git python3.12 python3.12-venv bubblewrap \
     libxkbcommon-dev libwayland-dev libx11-dev libgl1-mesa-dev \
     libwebkit2gtk-4.1-dev libgtk-3-dev
   ```

   The last two are needed for the web (Tauri) window. The tray icon probably also needs an app-indicator library that
   neither the README nor the installer lists; without it the window logs "no tray icon" and closing it quits
   (`desktop/tauri/src/background.rs`). The package name to add is **Unverified** (Tauri's Debian page names
   `libappindicator3-1`).

2. [Rust](https://rustup.rs) (checked with 1.98) and Node 20.19, or 22.12 and later (`frontend/package.json`; checked with 24).
   There is no pinned `rust-toolchain` file. **Proposed:** add one.
3. [Ollama](https://ollama.com), then:

   ```bash
   ollama pull qwen3.5:9b-q4_K_M
   ollama pull qwen3-embedding:0.6b     # about 7 GB together
   ```

4. Clone, into a path **without spaces**:

   ```bash
   git clone --branch rust-app https://github.com/notSylas/Docket.git
   cd Docket
   ```

5. Fetch once. The launcher builds offline afterwards.

   ```bash
   cargo fetch
   cargo fetch --manifest-path desktop/tauri/Cargo.toml
   (cd frontend && npm ci)
   scripts/launch/make-venv.sh --allow-network
   ```

   `make-venv.sh` creates `.venv-docket` from `packaging/requirements-lock.txt` (167 exact pins). Useful options:
   `--cpu` (CPU-only PyTorch lock), `--wheelhouse DIR` (fully offline), `--dest DIR`, `--dry-run`. By default it also
   installs a start-up hook that records model generations with this checkout's ledger; `--no-ledger-hook` leaves it out,
   which is what an end-user machine wants.

6. Check and start:

   ```bash
   ./docket diagnose
   ./docket start --ui web --data ~/docket-try     # the first start compiles and takes several minutes
   ./docket stop --data ~/docket-try
   ```

### 2.3 What is not in Git

| Item | Needed for | How to provide it |
|---|---|---|
| `.venv-docket` | the running application | `scripts/launch/make-venv.sh` |
| `agent/python/.venv` | tests, demo picture reading | `python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"` in `agent/python` |
| `agent/python/.venv-worker` | optional alternative worker environment (`DOCKET_WORKER_PYTHON`) | `pip install -e ".[semantic-experiment]"` |
| `frontend/node_modules` | web window | `npm ci` |
| Ollama models | every answer and import | `ollama pull` |
| PDF layout, table and OCR models | PDF and scanned-PDF import | `docket models install --profile documents`, or let Docling fetch into the Hugging Face cache. Whether a source run fetches them itself is **Unverified**: the launcher sets `HF_HUB_OFFLINE=1` (`kernel.sh`), so assume you must install them |
| `browser/.venv` and Google Chrome | demo browser only | `browser/README.md` |
| `computer-control/visual/vendor` | private virtual display (demo) | `../Research/research/m91-spectra-completion/DISPLAY_FEASIBILITY.md` (outside the repository) |
| `voice/.venv*`, `voice/models`, `voice/build` | voice | `voice/README.md` |
| Obscura binary | `--pages` (reading typed web addresses) | `packaging/obscura/` |
| Docker and a SearXNG image | internet lookup | `voice/kivon/searxng.sh` |
| Qwen4 weights and `llama-server` | `--qwen4` only | existing downloads (`QWEN4_DIR`, `LLAMA_SERVER`) |

Anything that lives beside the repository (`../Research`, `../Artifacts`, `../Archive`) does not come with a clone.

### 2.4 Start options

`./docket help` prints them (`scripts/launch/docket.sh`). The ones that matter:

| Option | Effect |
|---|---|
| `--ui web` | the Tauri window (Kivon). Default is the older egui window |
| `--data DIR` | the library. Default `~/docket-product` (`~/docket-demo` with `--demo`) |
| `--demo` | made-up mail, portal and sample documents |
| `--encrypt` | seal conversations, memory, reminders and records with a keyring key |
| `--ollama URL`, `--model NAME`, `--embed-model NAME` | model server and models |
| `--allow-remote` | permit a model server on another machine |
| `--pages`, `--gmail-client FILE`, `--no-app`, `--no-build`, `--python-query` | page reading, read-only Gmail, no window, skip the build, answer with the Python path |

Other commands: `status`, `diagnose`, `config [--all]`, `chat`, `voice`, `audio`, `backup`, `restore`, `key`, `version`.

### 2.5 Things that will trip you

- The service socket path has a 107-byte limit, so keep `--data` short.
- A non-empty folder that Docket did not create is refused as a library; so is the path `~/.local/share/docket`.
- A started (not demo, not temporary) library is remembered in `~/.config/docket/library`, and the `docket` command then
  uses it.
- `make test-python` picks `.venv-docket` when it exists. The lock has `pytest` but no `hypothesis`, so some tests may
  need `agent/python/.venv` instead (**Unverified**).

## 3. Today: the existing package

A developer preview for Ubuntu 24.04 x86_64. Unsigned. **Verified** from `packaging/`.

### 3.1 Building it

```mermaid
flowchart TD
  A["Committed source only"] --> B["Release build of service, windows and tools"]
  B --> C["Collect the Python wheels and check them against the lock"]
  C --> D["Copy document and OCR models, optional"]
  D --> E["Write licences, manifest and checksums"]
  E --> F["One tar archive"]
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
  class A,B,C,D,E,F card
```

```bash
OUT=/path/out PIP=/path/to/pip WHEEL_SOURCE=/path/wheelhouse \
RAPIDOCR_MODELS=/path/rapidocr/models HF_SRC=$HOME/.cache/huggingface/hub \
./packaging/build-dev-preview.sh
```

| Variable | Meaning |
|---|---|
| `OUT`, `PIP` | required |
| `WITH_MODELS=0` | leave document and OCR models out (PDF import then needs a later install) |
| `WHEEL_SOURCE`, `EXTRA_WHEELS` | wheel folders; without `WHEEL_SOURCE`, pip may download |
| `LOCK` | `packaging/requirements-lock-cpu.txt` for CPU-only PyTorch |
| `VOICE_SYSROOT` | include the voice program (`packaging/make-voice-sysroot.sh` makes it from three Ubuntu `-dev` packages) |
| `OBSCURA_ARCHIVE` | place the optional page reader beside the package |

It builds with `--locked --offline`, so Cargo and the npm cache must already be filled. It refuses modified tracked files.
The 2026-12-24 preview's unpacked package folder was 5.9 GB (`../Artifacts/packages/docket-preview-2026-12-24/pkg`);
how much of that is the archive itself is **Unverified**.

### 3.2 Installing, upgrading, removing

```bash
tar -xf docket-*.tar && cd docket-*/
./install.sh --menu --link-bin          # default prefix ~/.local/opt/docket-preview, no sudo, no network
~/.local/opt/docket-preview/bin/docket doctor
~/.local/opt/docket-preview/bin/docket models list
~/.local/opt/docket-preview/bin/docket-desktop
```

The installer checks SHA-256 sums, needs `python3.12` with `venv` on the machine, builds a private environment offline,
copies binaries and launchers, records any menu entry or links in `INSTALL-RECORD`, and reports missing system libraries.
A half-finished install is cleaned up on the next run.

What works straight after install (`packaging/README-INSTALL.md`): text, Markdown, CSV, Word, Excel, PowerPoint import and
questions, given a model server. **PDF import does not** until `docket models install --profile documents [--from DIR]`
(about 530 MB plus 32 MB). Voice needs its own models and three system libraries. Internet lookup is not included.

- **Upgrade:** unpack the new package and install into a **new** prefix (`--prefix`), because the installer refuses a
  folder that already holds an installation. With `--menu --link-bin` the entry and links move across. Back up first.
- **Uninstall:** `PREFIX/bin/docket-uninstall` removes the program only. `--remove-data --confirm-delete-my-data` also
  deletes Docket's data; `--dry-run` shows the list. The keyring key and the search container stay.

### 3.3 The second route: pipx (command line only)

```bash
pipx install --pip-args="-c $PWD/packaging/requirements-lock.txt" ./agent/python
```

This gives the `docket` maintenance command (sources, ingest, query, backup, doctor). It has no service and no window.
**Verified** (`README.md`, `agent/python/pyproject.toml`).

## 4. Production installation on each operating system

Everything in this section is **Proposed** unless marked otherwise.

### 4.1 Code work needed before any non-Linux installer

| Linux-only today | Windows replacement | macOS replacement |
|---|---|---|
| Unix socket between window, clients and service | named pipe with a per-user access list | Unix socket works; keep it in a short path |
| Approval channel inherited as descriptor 3, processes marked non-dumpable | inherited pipe handle, process access restrictions | inherited descriptor, hardened runtime |
| `bwrap` sandbox for PDF parsing, document parsing, legacy Office | AppContainer or restricted token plus job object | App Sandbox or a sandboxed helper |
| `openat2` file confinement | handle-based confinement with reparse-point checks | `openat` with no-follow checks |
| `renameat2` exchange for safe restore | two renames with a recovery journal | `renamex_np` with swap |
| `/proc` to find a running service and memory | process APIs | process APIs |
| `fcntl` / `flock` writer lock | `LockFileEx` | `flock` works |
| GTK dialogs, `xdg-open`, WebKitGTK | Tauri dialog plugin, Explorer, WebView2 | Tauri dialog plugin, Finder, WKWebView |
| Secret Service keyring through the system Python | DPAPI / Credential Manager | Keychain |
| Bash launchers | the window or a small Rust launcher starts and stops the service | same |

The approval window is a security boundary: the confirmation must stay native and outside the web view on every system.
The porting details belong to the platform document of this set.

### 4.2 What goes inside the installer

| Component | Bundle or prerequisite | How |
|---|---|---|
| Service (`docketd`) and `docket-cli` | bundle | Tauri [external binaries](https://v2.tauri.app/develop/sidecar/), one per target triple |
| Window | bundle | the Tauri application itself |
| egui fallback window | leave out | one window to sign and support |
| Python interpreter | bundle | [python-build-standalone](https://docs.astral.sh/python-build-standalone/), relocatable. Removes today's dependency on system `python3.12-venv` |
| Python packages | bundle, installed at build time | from a per-platform hash-locked file; never `pip install` on the user's machine. A virtual environment copied between paths is not reliably relocatable |
| PDFium | bundle | the `pypdfium2` wheel already carries it. The service looks only for `libpdfium.so` (`pdfium.rs`): add `pdfium.dll` and `libpdfium.dylib`, or set `DOCKET_PDFIUM_LIB` |
| PDF layout, table, OCR and tokenizer models | bundle in the full installer; separate "model pack" for the small one | fixed revisions and SHA-256, already listed in `inference/models/inventory_data.py`. Check each licence before redistributing |
| Ollama | **prerequisite** for consumers; optionally bundled for managed offline rollouts | see 4.3 |
| Answer and embedding models | never inside the program installer | downloaded on first run with consent, or an offline model pack |
| Voice | optional component | models and engines separately, licences per `voice/REPORT.md` |
| Demo fixtures, test apps, evaluation code | leave out | |

```mermaid
flowchart TD
  I["Docket installer"] --> W["Window"]
  W --> S["Docket service"]
  S --> P["Private Python worker and packages"]
  S --> D["PDF reader and document models"]
  S --> O["Ollama on this computer"]
  O --> M["Answer model and search model"]
  S --> L["Library in the user's own data folder"]
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
  class I,W,S,P,D,O,M,L card
```

Program files are read-only. Everything written at run time goes to the user's data folders (section 7). Today the package
copies OCR models into the installed `rapidocr` package folder; production must point OCR at a model folder instead.

### 4.3 Ollama: prerequisite or bundled

Facts, from Ollama's documentation:

- Windows: Windows 10 22H2 or newer; `OllamaSetup.exe` installs per user without administrator rights; a standalone zip
  exists for running it as a service or inside another product ([docs](https://docs.ollama.com/windows)).
- macOS: Sonoma (14) or newer; Apple Silicon uses the GPU, Intel is CPU only ([docs](https://docs.ollama.com/macos)).
- Linux: install script or manual tarball ([docs](https://docs.ollama.com/linux)).
- Licence: MIT ([licence](https://github.com/ollama/ollama/blob/main/LICENSE)). Model licences are separate.

| | Prerequisite (recommended first) | Bundled |
|---|---|---|
| Size and upkeep | small installer; Ollama updates itself or through IT | you ship and patch GPU libraries |
| Conflicts | none | must use a private port and model folder |
| User effort | one extra install | none |
| Offline | install Ollama and copy models first | one kit |

**Proposed:** first release treats Ollama as a prerequisite, detects it, and links to its installer. Later, offer an
"offline edition" that ships the standalone Ollama files as a child process of Docket on its own loopback port.

In every case, turn Ollama's cloud features off so that "local only" stays true: `OLLAMA_NO_CLOUD=1` or
`"disable_ollama_cloud": true` in `~/.ollama/server.json` ([FAQ](https://docs.ollama.com/faq)). Keep it listening on
`127.0.0.1` (its default).

### 4.4 Linux

- **Formats:** `.deb` as the main one, AppImage as the portable one. Flatpak and Snap are not recommended at first:
  their sandboxes conflict with the service's own `bwrap` sandbox (**Unverified**).
- **deb:** declare `libwebkit2gtk-4.1-0`, `libgtk-3-0`, the app-indicator library for the tray, `bubblewrap`; recommend
  `python3-secretstorage` unless the keyring helper is rewritten in Rust
  ([Tauri Debian](https://v2.tauri.app/distribute/debian/)).
- **Build base:** build on the oldest system you support that has WebKitGTK 4.1, such as Ubuntu 22.04 or Debian 12,
  otherwise the glibc requirement rises ([AppImage notes](https://v2.tauri.app/distribute/appimage/)). Today only 24.04 is
  checked.
- **Sandbox:** Ubuntu 24.04 restricts unprivileged user namespaces for some programs. The preview shipped a `bwrap` check;
  add an install-time check and a clear message (details **Unverified**).
- **Signing:** sign the apt repository; publish detached signatures for downloads (design already in
  `packaging/docs/SIGNING-UPDATE-ARCHITECTURE.md`, not implemented).

### 4.5 Windows

- **Formats:** NSIS `-setup.exe` for individuals (per user, no administrator, installs under `%LOCALAPPDATA%`); MSI for
  organisations. MSI can only be built on Windows
  ([Tauri Windows installer](https://v2.tauri.app/distribute/windows-installer/)).
- **WebView2:** for offline installs use the `offlineInstaller` mode (about 127 MB more).
- **Size limit:** NSIS and CAB-based MSI installers have limits around 2 GB
  ([NSIS](https://nsis.sourceforge.io/I_get_an_error_when_compiling_large_installers),
  [CAB](https://learn.microsoft.com/en-us/archive/blogs/windows_installer_team/what-are-the-upper-limits-of-the-cab-file-format)).
  The Python stack with PyTorch and models can approach this. Use the CPU-only PyTorch build, or split models and the
  runtime into separate packs. How Tauri behaves near the limit is **Unverified**.
- **Signing:** sign every `.exe`, `.dll` and `.pyd` you ship, and the installer. Options: an OV certificate, a cloud key
  vault, or Azure Artifact Signing through a custom sign command
  ([Tauri signing](https://v2.tauri.app/distribute/sign/windows/)). Since 2024 an EV certificate no longer gives instant
  SmartScreen reputation; reputation builds over time
  ([Microsoft](https://learn.microsoft.com/windows/apps/package-and-deploy/smartscreen-reputation)). Artifact Signing
  needs a paid Azure subscription. Its public certificates are open to organisations in the US, Canada, the EU, the UK,
  Australia, New Zealand, Japan, South Korea, Singapore, Switzerland, Norway and Israel, and to individual developers
  only in the US and Canada ([quickstart](https://learn.microsoft.com/en-us/azure/artifact-signing/quickstart)). If you
  do not qualify, plan on an OV certificate from a certificate authority.
- **Also:** long paths, spaces in paths, antivirus exclusions not required, and a firewall rule must not be needed (no
  network listener).

### 4.6 macOS

- **Formats:** a signed and notarised `.dmg` for individuals; a signed `.pkg` for device management. Apple Silicon only
  with current pins, minimum macOS 14.
- **Accounts:** Apple Developer Program, 99 USD a year
  ([details](https://developer.apple.com/programs/whats-included/)). A free account cannot notarise. Use a "Developer ID
  Application" certificate ([Tauri macOS signing](https://v2.tauri.app/distribute/sign/macos/)); a `.pkg` also needs a
  "Developer ID Installer" certificate.
- **Notarisation:** every executable and library, including all the Python `.so` and `.dylib` files, must be signed with
  the hardened runtime and a secure timestamp, then notarised and stapled
  ([Apple](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution)). Which
  entitlements the Python worker and PyTorch need is **Unverified**; budget time for it.
- **Permissions:** microphone and folder access prompts need usage descriptions in the app bundle.
- **Identifier:** `local.docket.kivon` should become a reverse-domain name you own **before** the first release, because it
  names the app's data folders.

### 4.7 Offline installer

```mermaid
flowchart TD
  A["Connected build machine"] --> B["Signed program installer"]
  A --> C["Document model pack"]
  A --> D["Ollama installer and language model pack"]
  B --> E["One offline kit with checksums"]
  C --> E
  D --> E
  E --> F["Carry to the target computer"]
  F --> G["Verify checksums and signatures"]
  G --> H["Install Ollama, then models, then Docket"]
  H --> I["Run the health check with the network off"]
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
  class A,B,C,D,E,F,G,H,I card
```

Ollama models cannot be installed from a folder by `docket models`; copy Ollama's model store from a connected machine
(`packaging/docs/MODELS.md`). Default stores: `/usr/share/ollama/.ollama/models` (Linux service), `~/.ollama/models`
(macOS), `C:\Users\<user>\.ollama\models` (Windows); `OLLAMA_MODELS` changes it ([FAQ](https://docs.ollama.com/faq)).

### 4.8 Updates

- Keep updates off by default and never silent. A check sends no identifier and no document data.
- Tauri's [updater](https://v2.tauri.app/plugin/updater/) requires signed updates (it cannot be turned off), works with a
  static JSON file you can host yourself, and uses AppImage, `.app.tar.gz`, NSIS or MSI. Losing the private key means
  existing installs can never be updated: keep it offline with a second copy.
- It does not update `.deb` installs or models: use the apt repository and `docket models`.
- Order of an update: verify signature, stop the service, back up the library, install, migrate the database, run the
  health check. An older version cannot use a migrated database, so rollback means restoring the backup.

### 4.9 Uninstall

Every installer removes the program, shortcuts, autostart entries and any private Ollama it started. It keeps the library
by default and offers a separate, explicit "also delete my data" step that lists what will go, as `docket-uninstall` does
today. Never delete the user's own source folders or a shared Ollama.

### 4.10 Release pipeline

One build machine or CI runner per operating system (no cross-building of release installers). For each: locked Rust,
npm and Python inputs; unit and lifecycle tests; build; sign; notarise (macOS); install on a clean virtual machine; run
the offline health check; publish with checksums, a software bill of materials and licences (`packaging/gen-licenses.py`
is a start).

## 5. User workflows

"Window" means the Kivon (Tauri) window. Its top bar has **Chat, History, Library, Activity**, plus internet status, new
conversation and Settings (`frontend/src/components/ApplicationShell.tsx`). The egui window is a fallback with different
screens.

### 5.1 Install

**Today:** sections 2 and 3. **Production:**

```mermaid
flowchart TD
  A["Download the installer"] --> B["System checks the signature"]
  B --> C["Run the installer"]
  C --> D{"Is Ollama present?"}
  D -->|no| E["Install Ollama from the link shown"]
  D -->|yes| F["Open Kivon"]
  E --> F
  F --> G["First-run checks"]
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
  class A,B,C,D,E,F,G card
```

### 5.2 First run

**Today (Verified):** the window waits for the service; after about 8 seconds without it, it shows how to start it. A
"Getting started" card lists three steps: check the model, add documents (Open Library), try the microphone (Test it), and
says what stays on the computer (`Welcome.tsx`). If no model can answer, a "model problem" card offers installed models, a
command to copy, and "Check again" (`ModelHelp.tsx`). The packaged launcher also runs a short health check first and shows a
desktop notice if something blocks. Settings, General, Introduction, "Show again" brings the card back.

```mermaid
flowchart TD
  A["Window opens"] --> B{"Service ready?"}
  B -->|no| C["Shows how to restart; reconnects by itself"]
  B -->|yes| D{"Model server and models ready?"}
  C --> B
  D -->|no| E["Model card: choose a model or copy the command"]
  E --> D
  D -->|yes| F["Add documents"]
  F --> G["Ask the first question"]
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
  class A,B,C,D,E,F,G card
```

**Production (Proposed):** a setup assistant that checks memory, disk and GPU; shows model size and licence; downloads with
progress and resume after consent (no terminal commands); offers encryption and makes the user save the recovery key;
states what never leaves the computer; and runs one sample question.

### 5.3 Choose the model server and model

**Today (Verified):**

1. Settings, Model. "Model in use" shows the model and whether it runs on this computer.
2. Choose **Answer model** and **Reasoning** (auto, off, low, medium, high, as the model offers), then **Save model
   choice**, then **Restart Kivon now** (or quit from the tray and open again).
3. The **Search model** is shown only. Changing it means re-indexing every document (`docket reindex`).
4. "What is installed" lists ready and missing parts.
5. **Advanced, Model server address:** `host:port` on this computer, or `https://host[:port]` elsewhere. A remote address
   is refused unless someone first ran `docket-provider allow-remote on`; the window never writes that permission
   (`desktop/tauri/src/endpoint.rs`).

```mermaid
flowchart TD
  A["Open Settings, Model"] --> B{"Server on this computer?"}
  B -->|yes| C["Pick an installed model"]
  B -->|no| D["Allow remote servers from the command line"]
  D --> E["Enter the secure address"]
  E --> F["Warning: questions and passages leave this computer"]
  F --> C
  C --> G["Save and restart"]
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
  class A,B,C,D,E,F,G card
```

Details (`packaging/docs/INFERENCE-CONFIG.md`): the settings file is `~/.config/docket/provider.env`; an environment
variable wins over it; `openai_compatible` servers are supported by the Python path, while the Rust document query path
speaks Ollama only; the conversation planner needs its own opt-in to use a remote server, and memory search always stays
local (`127.0.0.1:11434`), so a remote setup still needs a local Ollama.

### 5.4 Add documents

**Today (Verified):** Library, **Add documents** or **Add a folder**, or drag onto the window. A native chooser is used;
the web view never sees paths. Up to 200 files at a time; hidden files and links are skipped. Formats: PDF, DOCX, PPTX,
XLSX, CSV, TXT, MD, HTML, EML, MBOX, and legacy DOC/XLS/PPT/RTF when LibreOffice is installed (the README still says legacy
Office is unsupported; the chooser and settings include it, actual import **Unverified**). A progress card shows counts,
failures per file and **Stop adding**. Imported files are **copied** into the library; originals are not touched.

```mermaid
flowchart TD
  A["Choose or drop files"] --> B["Service checks each file"]
  B --> C["Copy into the library"]
  C --> D["Read text, tables and scans"]
  D --> E["Split and index"]
  E --> F{"All succeeded?"}
  F -->|yes| G["Documents added"]
  F -->|some| H["Failures listed by file; add them again after fixing"]
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
  class A,B,C,D,E,F,G,H card
```

- Search and sort the list; tick up to 50 documents to ask only about them (the tick is not kept across restarts).
- **Remove...** asks in a native dialog. Docket forgets the index and withdraws answers that cited it; your file stays.
- **Watched folders** (re-read on change) exist only on the command line: `docket sources add`, `docket ingest <id>`,
  `docket watch <id>`, `docket sources purge`, `docket library clean [--apply]`.
- Failed imports have no retry button (`packaging/KNOWN-LIMITATIONS.md`).

### 5.5 Ask and check sources

```mermaid
flowchart TD
  A["Type, or hold Space and speak"] --> B["Stages are shown while it works"]
  B --> C{"Supported by the sources?"}
  C -->|yes| D["Answer with numbered citations"]
  C -->|no| E["Says it does not know, or quotes the passage"]
  D --> F["Press a citation"]
  F --> G["Read the cited passage in the Source page"]
  G --> H["Back to the conversation"]
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
  class A,B,C,D,E,F,G,H card
```

**Verified** in `ConversationWorkspace.tsx`: copy, edit and ask again, stop (Esc), "Try again" after a failure, a note
"General answer, not checked against your documents" for ungrounded answers, and an offer to look something up online
("Just this once" or "Always allow") only when lookup is available and off. History groups conversations by day, searches
titles, and deletes with an 8-second **Undo**. Check important totals and percentages against the cited rows.

### 5.6 Approve actions

**Today (Verified):** something that changes state appears as a card in the chat and under Activity, "Waiting for you".
**Approve...** opens a native GTK dialog listing exactly what will happen, with **Later**, **Reject** and **Approve**;
Approve is disabled for 1.2 seconds. Only a window the service itself started can approve
(`agent/daemon/src/kernel/approver.rs`). If Settings says actions cannot be approved in this window, close it and open
Kivon from the applications menu. An action approval lasts 2 minutes by default; a memory or reminder proposal 15 minutes.

```mermaid
flowchart TD
  A["You ask for a change"] --> B["Card shows the request"]
  B --> C["Press Approve to open the native confirmation"]
  C --> D{"Your choice"}
  D -->|Approve| E["Done once, then checked"]
  D -->|Reject| F["Nothing changes"]
  D -->|Later or expired| G["Nothing changes; ask again if needed"]
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
  class A,B,C,D,E,F,G card
```

The installed launcher does not switch on mail or portal actions; in a source run with `--demo` they are simulations on
test data. The production design must keep
the native confirmation on Windows and macOS.

### 5.7 Reminders and memory

1. Say "Remind me to call the bank tomorrow at 10" or "Remember that my project code is A-17".
2. Approve the proposal (5.6).
3. Activity shows **Reminders and watches**, **Saved memory** and **Tasks**.
4. A due reminder raises a desktop notification (sound optional) and a notice with **Done**.
5. **Pause...**, **Resume...**, **Cancel...** and **Forget...** write the request into the message box for you to send.

Reminders fire only while Kivon is running. Closing the window hides it to the tray and turns the microphone off;
"Quit Kivon (reminders stop)" ends it. There is no start-at-login. **Proposed:** an opt-in start-at-login setting per
operating system, and a clear missed-reminder notice after the computer was off (current behaviour for missed ones
**Unverified**).

### 5.8 Voice

Settings, **Voice & audio**: pick microphone and speaker, voice, speed, volume, wake phrase, "Start voice when Kivon
opens", run microphone and speaker tests, mute. Hold Space to talk; tray menu has "Talk to Kivon"; default shortcut
Ctrl+Alt+Space (`desktop/tauri/src/prefs.rs`). English only. Built but not verified with a person at a microphone. When a
word is unsure it asks "Did you say this?". The source install writes what was said, as text, to `.kernel/voice.jsonl`.

### 5.9 Internet lookup and mail (off by default)

Settings, Privacy & data, "Look things up on the internet". The question's words go to search engines and weather
services; documents and mail do not. It needs a local search container (Docker and SearXNG) and is **not** in the package.
Read-only Gmail needs your own OAuth client file (`--gmail-client`, or `docket connectors add`). For a product whose
promise is "everything local", ship both disabled and let an administrator remove them entirely.

### 5.10 Settings reference

| Section | What it holds |
|---|---|
| General | text size, sounds, reminder sound, animation, introduction, shortcuts |
| Voice & audio | devices, voice, tests |
| Privacy & data | internet lookup, encryption state (read only), data folder with copy and open |
| Model | answer model, reasoning, search model (read only), installed parts, server address |
| About | version and what it can do |

Encryption cannot be switched on from the window: use `--encrypt` (source) or `docket-provider encrypt on` (package). It
covers conversations, memory, reminders, tasks and action records, not documents or their index. **Proposed:** move it into
the first-run assistant and recommend full-disk encryption there.

### 5.11 Backup and restore

**Today (Verified):** command line only.

```bash
./docket stop
./docket backup ~/Backups/docket-2026-12-28        # a new folder, or a name ending .zip
./docket key export                                # if encryption is on; keep it away from the backup
./docket restore ~/Backups/docket-2026-12-28 --force
```

In the package use `PREFIX/bin/docket backup` and `restore`, and `docket-record-key --export` / `--import`.

```mermaid
flowchart TD
  A["Close Kivon"] --> B["Make a backup outside the library"]
  B --> C["Save the recovery key if encrypted"]
  C --> D["Later: close Kivon again"]
  D --> E["Restore the backup"]
  E --> F{"Checks pass?"}
  F -->|yes| G["Library swapped; old one kept beside it"]
  F -->|no| H["Nothing replaced"]
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
  class A,B,C,D,E,F,G,H card
```

| In the backup | Not in the backup |
|---|---|
| database, search index, stored originals, imported and mail copies, preferences, feedback, conversations, memory, reminders, tasks, action records | settings under `~/.config/docket`, logs, models, browser sessions, sign-ins, the encryption key, your own source folders |

**Proposed:** Settings buttons for backup and restore, a scheduled local backup, a reminder to test a restore, and settings
included in the backup.

### 5.12 Upgrade

```mermaid
flowchart TD
  A["Close Kivon"] --> B["Back up"]
  B --> C["Install the new version"]
  C --> D["Database upgrades on first open"]
  D --> E{"Health check passes?"}
  E -->|yes| F["Re-read or re-index documents if the release notes say so"]
  E -->|no| G["Return to the old version and restore the backup"]
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
  class A,B,C,D,E,F,G card
```

- Source: `git pull`, repeat the fetch steps, start. Recreate the environment if the lock file changed (`make-venv.sh`
  only creates new ones, so remove or rename `.venv-docket` first).
- Before a schema upgrade a checked copy of the database (database only) is kept in `schema-backups/` for 14 days.
- After chunking changes: `docket ingest --rechunk --dry-run`, `docket ingest --rechunk`, `docket reindex`.

### 5.13 Move to a new machine

```mermaid
flowchart TD
  A["Old computer: close Kivon and back up"] --> B["Export the recovery key"]
  B --> C["New computer: install Kivon, Ollama and the same search model"]
  C --> D["Import the key"]
  D --> E["Restore the backup"]
  E --> F["Re-add watched folders"]
  F --> G["Run the health check and ask a known question"]
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
  class A,B,C,D,E,F,G card
```

Section 8 gives the limits.

### 5.14 Uninstall

- **Package:** `docket-uninstall` (3.2).
- **Source:** `./docket stop`; `./docket key delete` only if you will never read the encrypted records again; delete the
  checkout; delete `~/docket-product`, `~/docket-demo`, `~/.config/docket`, `~/.local/state/docket` if you want the data
  gone; `ollama rm` the models; `docker rm -f kivon-searxng` if used.

### 5.15 Errors and recovery

```mermaid
flowchart TD
  A["Something fails"] --> B{"Where?"}
  B -->|Window cannot connect| C["Close and reopen; it reconnects by itself"]
  B -->|Model not answering| D["Start Ollama or pick an installed model, then Check again"]
  B -->|File not added| E["Read the reason for that file, fix it, add again"]
  B -->|Answer failed| F["Press Try again"]
  B -->|Voice failed| G["Use default devices or Try again"]
  B -->|Library damaged or bad upgrade| H["Restore the latest backup"]
  C --> I["Still failing: run the health check and read the service log"]
  D --> I
  E --> I
  F --> I
  G --> I
  H --> I
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
  class A,B,C,D,E,F,G,H,I card
```

| Symptom | Cause | What to do |
|---|---|---|
| "already running for ..." | a service holds that library | open from the tray icon, or `./docket stop --data DIR` |
| Start warns no model server answers | Ollama stopped | it still starts; questions and imports fail until Ollama is up |
| "document text would leave it" | server address is not this machine | unset `OLLAMA_HOST`, or allow remote on purpose |
| Every PDF fails | layout models missing | `docket models install --profile documents` |
| Scanned PDF fails | OCR models missing | same command |
| Queries refuse to run | embedding model differs from the index | restore the model or `docket reindex` |
| "not a kernel scratch directory" | `--data` points at a non-empty foreign folder | choose an empty folder |
| Another Docket is writing | writer lock, waits 5 seconds | close the other window or command |
| Encrypted records unreadable | key missing on this machine | import the recovery key; without it they are lost |
| Socket path too long | deep data folder | shorter `--data` |

Logs: `<library>/.kernel/` (source); `~/.local/state/docket/` (package; last three kept, plus
`startup-diagnostics.txt`). `docket doctor` and `docket config` are the two first tools. The package has a small guard that
stops the service if the launcher is killed. **Proposed:** a "Save diagnostics" button that makes a local file the user can
read before sharing; nothing is sent automatically.

## 6. Administrator workflow: organisation rollout

**Today:** nothing exists for this. Settings are per user (`provider.env` and environment variables); there is no
system-wide policy file, no central management, no multi-user library and no role system. **Verified**. The package has not
been security-audited for untrusted multi-user machines.

**Proposed:**

```mermaid
flowchart TD
  A["Decide policy: models, local or in-house server, features"] --> B["Verify signatures and build an internal kit"]
  B --> C["Test on a clean pilot computer with the network off"]
  C --> D["Publish through device management"]
  D --> E["Install Ollama and preload models"]
  E --> F["Install Docket with the managed policy"]
  F --> G["Users complete the first-run assistant"]
  G --> H["Monitor versions, backups and support requests"]
  H --> I["Staged updates with a rollback plan"]
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
  class A,B,C,D,E,F,G,H,I card
```

- **Deploy:** MSI with Intune or Group Policy (`msiexec /i ... /qn`), signed `.pkg` with an MDM tool on macOS, apt
  repository with configuration management on Linux.
- **Managed policy file**, read before user settings and not overridable: server address, allowed models, remote inference
  on or off, internet lookup, mail, voice, page reading, encryption required, update channel, data folder.
  Locations: `/etc/docket/policy`, `HKLM\Software\Policies\<vendor>\Docket`, a macOS configuration profile. Today the
  nearest lever is `DOCKET_PROFILE=core` (documents only; voice, browser and computer control off), and it is read by the
  launchers, not by the service.
- **Shared model server option:** one in-house GPU server over HTTPS with a token (`DOCKET_INFERENCE_AUTH_FILE`). Users'
  questions and passages then travel to it, so say so in your privacy notice. The planner needs its second opt-in, and each
  client still needs a local Ollama for memory embeddings.
- **Keys:** decide who holds recovery keys. There is no escrow today.
- **Data:** one library per user account, on the local disk (not a network share or a sync folder: locks and SQLite need a
  local file system).
- **Offboarding:** back up or delete per retention rules; `docket-uninstall --remove-data --confirm-delete-my-data`.
- **Compliance:** ship the licence inventory and a software bill of materials; record model licences.

## 7. Data locations

### 7.1 Today (Verified, Linux)

| Data | From source | Installed package |
|---|---|---|
| Program | the checkout | `~/.local/opt/docket-preview` |
| Library (database, index, evidence store, imports) | `~/docket-product`, `~/docket-demo`, or `--data` | `~/.local/share/docket` (`DOCKET_DATA_DIR`) |
| Conversations, memory, reminders, records | `<library>/.kernel/records` | `<library>/kernel` |
| Socket | `<library>/.kernel/d.sock` | `$XDG_RUNTIME_DIR/docket/docketd.sock` |
| Logs | `<library>/.kernel/` | `~/.local/state/docket/` |
| Settings | `~/.config/docket/` (`provider.env`, `lookup`, `library`, `kivon-window.json`) | same |
| Started libraries | `~/.local/state/docket/started` | not used |
| Internet lookup record | `voice/data/kivon/outbound.jsonl` inside the checkout | not included |
| Document models | Hugging Face cache | `PREFIX/models/hf`; OCR inside the environment |
| Encryption key | desktop keyring (`application=docket`, `purpose=record-key`) | same |
| Ollama models | Ollama's own store | same |

Window preferences such as animation, sounds and "welcomed" are kept by the web view in its own storage (location
**Unverified**). The command-line default is `~/.local/share/docket`, unless `~/.config/docket/library` names another.

### 7.2 Proposed, per operating system

| Data | Linux | Windows | macOS |
|---|---|---|---|
| Program | `/usr/lib/docket` or the AppImage | `%LOCALAPPDATA%\Programs\Docket` (per user) or `Program Files\Docket` | `/Applications/Kivon.app` |
| Library and records | `$XDG_DATA_HOME/docket/library` | `%LOCALAPPDATA%\Docket\library` | `~/Library/Application Support/Docket/library` |
| Settings | `$XDG_CONFIG_HOME/docket` | `%LOCALAPPDATA%\Docket\config` | `.../Application Support/Docket/config` |
| Logs | `$XDG_STATE_HOME/docket` | `%LOCALAPPDATA%\Docket\logs` | `~/Library/Logs/Docket` |
| Models | `.../docket/models` | `%LOCALAPPDATA%\Docket\models` | `.../Application Support/Docket/models` |
| Communication | runtime-folder socket | named pipe | socket in a short per-user temporary path |
| Key | Secret Service | Credential Manager / DPAPI | Keychain |

Keep records at one relative path (`library/kernel`) on every system and in every install kind. Use `%LOCALAPPDATA%`, not
the roaming profile, so private documents are not copied to servers. Keep a fixed upgrade path for existing Linux users
from `~/.local/share/docket`.

## 8. Moving a library between machines and operating systems

### 8.1 Where absolute paths are stored (Verified)

| Place | Column or field | Rewritten by restore? |
|---|---|---|
| `sources` | `path` | only under `imports/` or `connectors/` |
| `authorized_sources` | `scope_path` | same |
| `evidence_versions` | `file_path` | same |
| `ingest_queue` | `file_path` | same |
| `ingestion_file_results` | `path` | same |
| `removals/*.json` | `path` | same |
| `backup.json` | `data_dir` | used as the old prefix |

Kernel records and LanceDB contents were not inspected for stored paths (**Unverified**). With `DOCKET_REFERENCE_MODE=true`
(off by default) originals are **not copied** into the library, so a backup does not contain them.

### 8.2 What works today

| Move | Expected result |
|---|---|
| Same OS, same install kind, other machine or folder | Imported documents work; watched folders work only if they exist at the same absolute path |
| Source install to packaged install | Documents move; records stay under `.kernel/records` and are not picked up (move them by design, not by hand, until tested) |
| Linux to Windows or macOS | Not possible today: no build. After porting, stored paths use `/` and need separator-aware rewriting |

Other limits: restore needs Linux (`renameat2`, `/proc`); folder backups made by the Rust or Python side are compatible
(format version 1), `.zip` needs Python; the database revision must not be newer than the program; the same embedding model
must be present or you must re-index.

### 8.3 Production design (Proposed)

```mermaid
flowchart TD
  A["Export from the old computer"] --> B["Paths stored relative to the library"]
  B --> C["Key exported separately"]
  C --> D["Import on the new computer"]
  D --> E{"Watched folder found?"}
  E -->|yes| F["Link it"]
  E -->|no| G["Ask the user to choose its new place"]
  F --> H["Verify checksums and counts"]
  G --> H
  H --> I["Re-index only if the search model differs"]
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
  class A,B,C,D,E,F,G,H,I card
```

Work items:

1. Store paths inside the library as relative, `/`-separated values.
2. Give each watched folder an identity and a mapping step on import.
3. Unify the records folder and migrate existing `.kernel/records` once.
4. A backup format version 2 that records the source OS and includes settings (never secrets).
5. Handle names that differ on the target: Windows reserved names and characters, case-insensitive file systems, Unicode
   normalisation on macOS.
6. Test a round trip for every pair of systems as a release gate.

## 9. Release acceptance checklist

Proposed. All on a clean virtual machine per operating system.

1. Install with no developer tools present; no terminal needed.
2. Offline install from the kit, then run with the network off.
3. Watch the network during a full session: only loopback traffic.
4. Paths with spaces and non-English user names.
5. Add each file type, including a scanned PDF; ask; open the citation.
6. Approve, reject and let lapse; reminder fires after closing to tray.
7. Back up, uninstall, reinstall, restore; then restore on a second machine.
8. Upgrade from the previous release; roll back using the backup.
9. Uninstall leaves data; "delete my data" removes exactly the listed items.
10. Signatures, notarisation and checksums verify; licences are included.
11. Keyboard-only and screen-reader pass (not done today).

## 10. Unverified and open items

- Nothing here was executed, including the fresh-clone steps.
- Whether a source run can import PDFs without installing the document models first.
- The tray library package name; Flatpak or Snap compatibility; `bwrap` restrictions on other distributions.
- Legacy Office import end to end.
- Entitlements for notarising the Python and PyTorch files; installer size per platform; Tauri behaviour near 2 GB.
- Windows and macOS wheel availability for **all** 167 pins (only the large native ones were spot-checked). The lock also
  lists NVIDIA packages that are Linux-only, so each platform needs its own lock.
- Model redistribution licences for an offline kit.
- Missed reminders after shutdown; web view storage location; paths inside kernel records.
- Your eligibility for Windows cloud signing (depends on country and legal entity).

## 11. External sources

Checked 2026-12-28.

- Tauri: [Windows installer](https://v2.tauri.app/distribute/windows-installer/),
  [Windows signing](https://v2.tauri.app/distribute/sign/windows/), [macOS signing](https://v2.tauri.app/distribute/sign/macos/),
  [Debian](https://v2.tauri.app/distribute/debian/), [AppImage](https://v2.tauri.app/distribute/appimage/),
  [sidecars](https://v2.tauri.app/develop/sidecar/), [updater](https://v2.tauri.app/plugin/updater/)
- Ollama: [Windows](https://docs.ollama.com/windows), [macOS](https://docs.ollama.com/macos),
  [Linux](https://docs.ollama.com/linux), [FAQ](https://docs.ollama.com/faq),
  [licence](https://github.com/ollama/ollama/blob/main/LICENSE)
- Apple: [notarisation](https://developer.apple.com/documentation/security/notarizing-macos-software-before-distribution),
  [programme](https://developer.apple.com/programs/whats-included/)
- Microsoft: [SmartScreen reputation](https://learn.microsoft.com/windows/apps/package-and-deploy/smartscreen-reputation),
  [Artifact Signing quickstart](https://learn.microsoft.com/en-us/azure/artifact-signing/quickstart),
  [CAB limits](https://learn.microsoft.com/en-us/archive/blogs/windows_installer_team/what-are-the-upper-limits-of-the-cab-file-format)
- Other: [NSIS size limit](https://nsis.sourceforge.io/I_get_an_error_when_compiling_large_installers),
  [python-build-standalone](https://docs.astral.sh/python-build-standalone/),
  [PyTorch Intel Mac end](https://dev-discuss.pytorch.org/t/pytorch-macos-x86-builds-deprecation-starting-january-2024/1690),
  PyPI release files for `torch 2.14.0` and `lancedb 0.39.0`
