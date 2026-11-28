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
PREFIX="$("$PY" -c 'import os, sys; print(os.path.abspath(sys.argv[1]))' "$PREFIX")"
if [ -e "$PREFIX/venv" ]; then echo "error: $PREFIX already holds an installation; remove it or choose another prefix." >&2; exit 1; fi

( cd "$HERE" && sha256sum --quiet -c SHA256SUMS ) || { echo "error: package checksum verification failed." >&2; exit 1; }

mkdir -p "$PREFIX/bin" "$PREFIX/models"
"$PY" -m venv "$PREFIX/venv"
"$PREFIX/venv/bin/pip" install --quiet --disable-pip-version-check --no-index --only-binary=:all: --find-links "$HERE/wheelhouse" \
  -r "$HERE/requirements-lock.txt" docket
"$PREFIX/venv/bin/pip" check
# OCR models into the environment so nothing is fetched from the network on first use.
OCRDIR="$("$PREFIX/venv/bin/python" -c 'import rapidocr, os; print(os.path.join(os.path.dirname(rapidocr.__file__), "models"))')"
mkdir -p "$OCRDIR"; cp -a "$HERE/models/rapidocr/." "$OCRDIR/"
install -m 0755 "$HERE/bin/docketd" "$HERE/bin/docket-app" "$PREFIX/bin/"
cp -a "$HERE/models/hf" "$PREFIX/models/"
cp "$HERE/MANIFEST.json" "$HERE/README-INSTALL.md" "$HERE/KNOWN-LIMITATIONS.md" "$PREFIX/"

# Launchers carry the whole environment so nothing depends on the shell or the source tree.
{
  printf '#!/usr/bin/env bash\n'
  # The daemon splits DOCKET_WORKER_CMD on whitespace. Resolve the worker via
  # PATH so an installation prefix containing spaces still launches correctly.
  printf 'export PATH=%q:"$PATH"\n' "$PREFIX/venv/bin"
  printf 'export DOCKET_WORKER_CMD=%q\n' 'docket worker'
  printf 'export DOCKETD_BIN=%q\n' "$PREFIX/bin/docketd"
  printf 'export HF_HOME=%q\n' "$PREFIX/models/hf"
  printf 'export HF_HUB_OFFLINE=1\n'
  printf 'exec %q "$@"\n' "$PREFIX/bin/docket-app"
} > "$PREFIX/bin/docket-desktop"
{
  printf '#!/usr/bin/env bash\n'
  printf 'export HF_HOME=%q\n' "$PREFIX/models/hf"
  printf 'export HF_HUB_OFFLINE=1\n'
  printf 'exec %q "$@"\n' "$PREFIX/venv/bin/docket"
} > "$PREFIX/bin/docket"
chmod 0755 "$PREFIX/bin/docket-desktop" "$PREFIX/bin/docket"
echo "Installed to $PREFIX"
echo "Run:  $PREFIX/bin/docket-desktop     (needs Ollama with the models listed in README-INSTALL.md)"
echo "Check: $PREFIX/bin/docket doctor"

# The desktop app loads these at run time, so a missing one only shows up when it
# fails to start. Report them; installing system packages stays with the user.
LDCONFIG="$(command -v ldconfig || echo /sbin/ldconfig)"
if libs="$("$LDCONFIG" -p 2>/dev/null)" && [ -n "$libs" ]; then
  missing=()
  for pair in libX11.so.6:libx11-6 libX11-xcb.so.1:libx11-xcb1 libXcursor.so.1:libxcursor1 \
              libXi.so.6:libxi6 libxkbcommon.so.0:libxkbcommon0 libxkbcommon-x11.so.0:libxkbcommon-x11-0 \
              libEGL.so.1:libegl1 libGL.so.1:libgl1; do
    case "$libs" in *"${pair%%:*} "*) ;; *) missing+=("${pair##*:}") ;; esac
  done
  if [ "${#missing[@]}" -gt 0 ]; then
    echo "warning: the desktop app needs system libraries that were not found. Install them with:"
    echo "  sudo apt install ${missing[*]}"
  fi
fi
