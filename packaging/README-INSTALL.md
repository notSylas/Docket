# Docket developer preview: installation

Internal developer-preview build for Ubuntu 24.04 (x86_64). Not a public release.

## What you need on the machine
- Ubuntu 24.04 desktop with X11 or Wayland and these graphics libraries: `sudo apt install libx11-6 libx11-xcb1 libxcursor1 libxi6 libxkbcommon0 libxkbcommon-x11-0 libegl1 libgl1` (plus `libwayland-client0` on Wayland). `install.sh` warns about any it cannot find. On an offline machine, install them before disconnecting.
- `python3.12` and `python3.12-venv` (apt packages).
- **Ollama running locally** (http://127.0.0.1:11434) with the two models pulled: `qwen3:14b` (answers) and `qwen3-embedding:0.6b` (search). They are not bundled (about 10 GB); see MANIFEST.json for the expected names.
- Optional: LibreOffice (`soffice`) to read legacy .doc/.xls/.ppt files.

## Install (no sudo, no network)
```
tar -xf docket-dev-preview-*.tar
cd docket-dev-preview-*/
./install.sh                 # or ./install.sh /some/prefix
~/.local/share/docket-preview/bin/docket doctor    # checks setup, changes nothing
~/.local/share/docket-preview/bin/docket-desktop   # starts the app (and the local service)
```
The installer verifies SHA256SUMS, creates a private Python environment from the bundled wheelhouse (`--no-index`), copies the two Rust binaries and the layout/OCR model assets, and writes two launchers. It touches nothing outside the prefix.

## Data
Your library lives in `~/.local/share/docket` (override with `DOCKET_DATA_DIR`). Uninstall = delete the prefix; the library is separate and is never removed.

## Use
Import documents from the Import screen (Ctrl+3), browse them in Library, select documents and ask in the Assistant. The first PDF/Office import loads document-analysis models and takes longer.

## Developer Preview 2 CPU build
The CPU candidate uses `requirements-lock-cpu.txt` at build time (copied into the
archive as `requirements-lock.txt`). Torch 2.14.0+cpu and Torchvision 0.29.0+cpu
replace the CUDA builds. NVIDIA, CUDA and Triton wheels are excluded. The layout,
accurate table-structure, RapidOCR and embedding tokenizer assets are bundled;
the unused "fast" table model and build/test tools are not. Setup (Ctrl+4)
shows service, worker, Ollama and model readiness. Copy commands are manual;
Docket never downloads Ollama or its models automatically.

All preview versions share the default prefix. To keep an earlier preview
installed, pass a new one: `./install.sh ~/.local/share/docket-preview-2.1`.
