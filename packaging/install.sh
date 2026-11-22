#!/usr/bin/env bash
# Docket developer-preview installer. User-level only: no sudo, no system files,
# no network. Usage: ./install.sh [PREFIX]   (default ~/.local/share/docket-preview)
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PREFIX="${1:-$HOME/.local/share/docket-preview}"
PY="${PYTHON:-python3.12}"

if ! command -v "$PY" >/dev/null 2>&1; then
  echo "error: $PY not found. Docket needs Python 3.12 (apt package python3.12 and python3.12-venv)." >&2; exit 1
fi
"$PY" -c 'import sys, venv; sys.exit(0 if sys.version_info[:2] == (3, 12) else 1)' 2>/dev/null \
  || { echo "error: $PY is not Python 3.12 with the venv module." >&2; exit 1; }
if [ -e "$PREFIX/venv" ]; then echo "error: $PREFIX already holds an installation; remove it or choose another prefix." >&2; exit 1; fi

( cd "$HERE" && sha256sum --quiet -c SHA256SUMS ) || { echo "error: package checksum verification failed." >&2; exit 1; }

mkdir -p "$PREFIX/bin" "$PREFIX/models"
"$PY" -m venv "$PREFIX/venv"
"$PREFIX/venv/bin/pip" install --quiet --no-index --find-links "$HERE/wheelhouse" \
  -r "$HERE/requirements-lock.txt" docket
# OCR models into the environment so nothing is fetched from the network on first use.
OCRDIR="$("$PREFIX/venv/bin/python" -c 'import rapidocr, os; print(os.path.join(os.path.dirname(rapidocr.__file__), "models"))')"
mkdir -p "$OCRDIR"; cp -a "$HERE/models/rapidocr/." "$OCRDIR/"
install -m 0755 "$HERE/bin/docketd" "$HERE/bin/docket-app" "$PREFIX/bin/"
cp -a "$HERE/models/hf" "$PREFIX/models/"
cp "$HERE/MANIFEST.json" "$HERE/README-INSTALL.md" "$HERE/KNOWN-LIMITATIONS.md" "$PREFIX/"

# Launchers carry the whole environment so nothing depends on the shell or the source tree.
cat > "$PREFIX/bin/docket-desktop" <<LAUNCH
#!/usr/bin/env bash
export DOCKET_WORKER_CMD="$PREFIX/venv/bin/docket worker"
export DOCKETD_BIN="$PREFIX/bin/docketd"
export HF_HOME="$PREFIX/models/hf"
export HF_HUB_OFFLINE=1
exec "$PREFIX/bin/docket-app" "\$@"
LAUNCH
cat > "$PREFIX/bin/docket" <<LAUNCH
#!/usr/bin/env bash
export HF_HOME="$PREFIX/models/hf"
export HF_HUB_OFFLINE=1
exec "$PREFIX/venv/bin/docket" "\$@"
LAUNCH
chmod 0755 "$PREFIX/bin/docket-desktop" "$PREFIX/bin/docket"
echo "Installed to $PREFIX"
echo "Run:  $PREFIX/bin/docket-desktop     (needs Ollama with the models listed in README-INSTALL.md)"
echo "Check: $PREFIX/bin/docket doctor"
