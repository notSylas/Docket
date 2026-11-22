# Docket developer preview: installation

Internal developer-preview build for Ubuntu 24.04 (x86_64). Not a public release.

## What you need on the machine
- Ubuntu 24.04 desktop with X11 or Wayland and the usual graphics libraries (libx11, libxkbcommon, libegl/libgl, libwayland-client).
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
