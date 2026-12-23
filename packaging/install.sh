#!/usr/bin/env bash
# Docket installer. User-level only: no sudo, no system files, no network.
#   ./install.sh [PREFIX] [--menu]        (default PREFIX ~/.local/share/docket-preview)
#   --menu   also add an application-menu entry (~/.local/share/applications/docket.desktop); removed by docket-uninstall
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="${PYTHON:-python3.12}"
PREFIX=""; MENU=0
for a in "$@"; do case "$a" in --menu) MENU=1 ;; -h|--help) sed -n 2,5p "$0"; exit 0 ;; -*) echo "error: unknown option $a" >&2; exit 2 ;; *) PREFIX="$a" ;; esac; done
PREFIX="${PREFIX:-$HOME/.local/share/docket-preview}"

if ! command -v "$PY" >/dev/null 2>&1; then
  echo "error: $PY not found. Docket needs Python 3.12 (apt packages python3.12 and python3.12-venv)." >&2; exit 1
fi
"$PY" -c 'import sys, venv; sys.exit(0 if sys.version_info[:2] == (3, 12) else 1)' 2>/dev/null \
  || { echo "error: $PY is not Python 3.12 with the venv module." >&2; exit 1; }
PREFIX="$("$PY" -c 'import os, sys; print(os.path.abspath(sys.argv[1]))' "$PREFIX")"
if [ -e "$PREFIX/venv" ]; then echo "error: $PREFIX already holds an installation; run its docket-uninstall or choose another prefix." >&2; exit 1; fi

( cd "$HERE" && sha256sum --quiet -c SHA256SUMS ) || { echo "error: package checksum verification failed." >&2; exit 1; }

mkdir -p "$PREFIX"/{bin,lib,share,docs,models,voice}
"$PY" -m venv "$PREFIX/venv"
"$PREFIX/venv/bin/pip" install --quiet --disable-pip-version-check --no-index --only-binary=:all: --find-links "$HERE/wheelhouse" \
  -r "$HERE/requirements-lock.txt" docket
"$PREFIX/venv/bin/pip" check
# Make the environment movable: console scripts get a shebang that does not name this folder (the launchers do not use them
# either; they run `python -m docket`). pyvenv.cfg only names the system Python, so nothing else carries the prefix.
"$PREFIX/venv/bin/python" -I - "$PREFIX/venv/bin" <<'PYS'
import os, sys
d = sys.argv[1]
for name in os.listdir(d):
    p = os.path.join(d, name)
    if os.path.islink(p) or not os.path.isfile(p): continue
    with open(p, "rb") as f: head = f.read(2)
    if head != b"#!": continue
    data = open(p, "rb").read()
    first, _, rest = data.partition(b"\n")
    if first.rstrip().endswith(b"/venv/bin/python") or first.rstrip().endswith(b"/venv/bin/python3"):
        new = b"#!/bin/sh\n'''exec' \"$(dirname \"$(readlink -f \"$0\")\")/python\" \"$0\" \"$@\"\n' '''\n" + rest
        mode = os.stat(p).st_mode
        with open(p, "wb") as f: f.write(new)
        os.chmod(p, mode)
PYS
# OCR models into the environment so nothing is fetched from the network on first use.
if [ -n "$(ls -A "$HERE/models/rapidocr" 2>/dev/null)" ]; then
  OCRDIR="$("$PREFIX/venv/bin/python" -c 'import rapidocr, os; print(os.path.join(os.path.dirname(rapidocr.__file__), "models"))')"
  mkdir -p "$OCRDIR"; cp -a "$HERE/models/rapidocr/." "$OCRDIR/"
else
  echo "note: this package carries no OCR/Docling models; PDF import needs them (README-INSTALL.md)."
fi
cp -a "$HERE/models/hf" "$PREFIX/models/" 2>/dev/null || true

for b in docketd docket-app docket-kivon docket-voice-rd; do
  if [ -f "$HERE/bin/$b" ]; then install -m 0755 "$HERE/bin/$b" "$PREFIX/bin/"; fi
done
install -m 0755 "$HERE"/launcher/docket "$HERE"/launcher/docket-desktop "$HERE"/launcher/docket-desktop-egui \
  "$HERE"/launcher/docket-daemon "$HERE"/launcher/docket-stop "$HERE"/launcher/docket-voice "$PREFIX/bin/"
install -m 0755 "$HERE/uninstall.sh" "$PREFIX/bin/docket-uninstall"
install -m 0644 "$HERE/launcher/docket-env.sh" "$PREFIX/lib/docket-env.sh"
install -m 0644 "$HERE/share/kernel-settings.json" "$HERE/share/kivon.toml" "$PREFIX/share/"
cp -a "$HERE/docs/." "$PREFIX/docs/"
cp -a "$HERE/licenses" "$PREFIX/licenses"
cp "$HERE/MANIFEST.json" "$HERE/README-INSTALL.md" "$HERE/KNOWN-LIMITATIONS.md" "$PREFIX/"

if [ "$MENU" = 1 ]; then
  APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"; mkdir -p "$APPS"
  # A .desktop file needs an absolute path; it is generated here, in the user's own folder, and removed by docket-uninstall.
  printf '[Desktop Entry]\nType=Application\nName=Docket\nComment=Local document assistant\nExec=%s/bin/docket-desktop\nTerminal=false\nCategories=Office;Utility;\nX-Docket-Prefix=%s\n' "$PREFIX" "$PREFIX" > "$APPS/docket.desktop"
  echo "Menu entry: $APPS/docket.desktop"
fi
echo "Installed to $PREFIX"
echo "Run:    $PREFIX/bin/docket-desktop     (needs a model server; see $PREFIX/docs/INFERENCE-CONFIG.md)"
echo "Check:  $PREFIX/bin/docket doctor"
echo "Remove: $PREFIX/bin/docket-uninstall   (your library is kept unless you ask otherwise)"

# The desktop window loads these at run time, so a missing one only shows up when it fails to start. Report them;
# installing system packages stays with the user.
LDCONFIG="$(command -v ldconfig || echo /sbin/ldconfig)"
if libs="$("$LDCONFIG" -p 2>/dev/null)" && [ -n "$libs" ]; then
  missing=()
  for pair in libwebkit2gtk-4.1.so.0:libwebkit2gtk-4.1-0 libgtk-3.so.0:libgtk-3-0t64 libX11.so.6:libx11-6 libX11-xcb.so.1:libx11-xcb1 \
              libXcursor.so.1:libxcursor1 libXi.so.6:libxi6 libxkbcommon.so.0:libxkbcommon0 libxkbcommon-x11.so.0:libxkbcommon-x11-0 \
              libEGL.so.1:libegl1 libGL.so.1:libgl1; do
    case "$libs" in *"${pair%%:*} "*) ;; *) missing+=("${pair##*:}") ;; esac
  done
  if [ "${#missing[@]}" -gt 0 ]; then
    echo "warning: the desktop window needs system libraries that were not found. Install them with:"
    echo "  sudo apt install ${missing[*]}"
  fi
  if [ -f "$PREFIX/bin/docket-voice-rd" ]; then
    vmiss=()
    for pair in libasound.so.2:libasound2t64 libspeexdsp.so.1:libspeexdsp1 libwebrtc_audio_processing.so.1:libwebrtc-audio-processing1; do
      case "$libs" in *"${pair%%:*} "*) ;; *) vmiss+=("${pair##*:}") ;; esac
    done
    [ "${#vmiss[@]}" -eq 0 ] || echo "note: voice (optional) needs: sudo apt install ${vmiss[*]}"
  fi
fi
