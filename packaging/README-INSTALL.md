# Docket developer preview: installation

Internal developer-preview build for Ubuntu 24.04 (x86_64). Not a public release.

## What you need on the machine
- Ubuntu 24.04 desktop with X11 or Wayland and these graphics libraries: `sudo apt install libx11-6 libx11-xcb1 libxcursor1 libxi6 libxkbcommon0 libxkbcommon-x11-0 libegl1 libgl1` (plus `libwayland-client0` on Wayland). `install.sh` warns about any it cannot find. On an offline machine, install them before disconnecting.
- `python3.12` and `python3.12-venv` (apt packages).
- **Ollama running locally** (http://127.0.0.1:11434) with the two models pulled: `qwen3:14b` (answers) and `qwen3-embedding:0.6b` (search). They are not bundled (about 10 GB); see MANIFEST.json for the expected names.
- Optional: LibreOffice (`soffice`) to read .rtf and legacy .doc/.xls/.ppt files.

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

## Developer Preview 3
CPU build: Torch 2.14.0+cpu and Torchvision 0.29.0+cpu; NVIDIA, CUDA and Triton
wheels are excluded. All layout, table, RapidOCR and embedding tokenizer assets
are bundled. Setup (Ctrl+4) shows service, worker, Ollama and model readiness.
Copy commands are manual; Docket never downloads Ollama or its models
automatically.

Changes since Preview 2.1: imports work immediately after start-up; PDF citations
carry the correct page; unchanged passages are no longer reported as differing
from the excerpt; large text files import much faster; PDF imports use less
memory. Read KNOWN-LIMITATIONS.md before relying on any answer.

All preview versions share the default install prefix and library. To keep an
earlier preview installed, pass a new prefix:
`./install.sh ~/.local/share/docket-preview-3`. To try this preview without
touching an existing library, and to get corrected PDF page numbers, start it on
a new library folder:
`DOCKET_DATA_DIR=~/docket-preview-3-library ~/.local/share/docket-preview-3/bin/docket-desktop`
