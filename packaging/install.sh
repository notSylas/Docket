#!/usr/bin/env bash
# Docket installer. User-level only: no sudo, no system files, no network.
#   ./install.sh [PREFIX | --prefix PREFIX] [--menu] [--link-bin] [--with-obscura FILE]
#   default PREFIX ~/.local/opt/docket-preview
#   --menu            also add an application-menu entry (~/.local/share/applications/docket.desktop)
#   --link-bin        also link the commands into ~/.local/bin (docket, docket-desktop, docket-daemon, docket-stop, docket-provider,
#                     docket-obscura, docket-uninstall); only links that point into PREFIX are ever removed
#   --with-obscura F  install the optional page reader from F (binary or docket-obscura-*.tar.gz); reading stays off until enabled
# Everything created outside PREFIX is listed in PREFIX/INSTALL-RECORD and removed by docket-uninstall, and nothing else.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="${PYTHON:-python3.12}"
PREFIX=""; MENU=0; LINK=0; OBSCURA=""
while [ $# -gt 0 ]; do case "$1" in
  --menu) MENU=1 ;; --link-bin) LINK=1 ;;
  --prefix) PREFIX="${2:?--prefix needs a folder}"; shift ;;
  --with-obscura) OBSCURA="$(readlink -f "${2:?--with-obscura needs a file}")"; shift ;;
  -h|--help) sed -n 2,11p "$0"; exit 0 ;; -*) echo "error: unknown option $1" >&2; exit 2 ;; *) PREFIX="$1" ;; esac; shift; done
PREFIX="${PREFIX:-$HOME/.local/opt/docket-preview}"

if ! command -v "$PY" >/dev/null 2>&1; then
  echo "error: $PY not found. Docket needs Python 3.12 (apt packages python3.12 and python3.12-venv)." >&2; exit 1
fi
"$PY" -c 'import sys, venv; sys.exit(0 if sys.version_info[:2] == (3, 12) else 1)' 2>/dev/null \
  || { echo "error: $PY is not Python 3.12 with the venv module." >&2; exit 1; }
PREFIX="$("$PY" -c 'import os, sys; print(os.path.abspath(sys.argv[1]))' "$PREFIX")"
# INSTALL-RECORD.tmp exists only while an installation is unfinished: what it left is removed and the install starts again.
# The names below are all this script creates inside PREFIX.
OURS=(bin lib libexec share docs models voice venv licenses MANIFEST.json README-INSTALL.md KNOWN-LIMITATIONS.md PRIVACY.md INSTALL-RECORD.tmp)
remove_partial() {
  local kind path n
  if [ -f "$PREFIX/INSTALL-RECORD.tmp" ]; then
    while read -r kind path; do
      case "$kind" in
        link) if [ -L "$path" ]; then case "$(readlink "$path")" in "$PREFIX"/*) rm -f "$path" ;; esac; fi ;;
        menu) if grep -qxF "X-Docket-Prefix=$PREFIX" "$path" 2>/dev/null; then rm -f "$path"; fi ;;
      esac
    done < "$PREFIX/INSTALL-RECORD.tmp"
  fi
  for n in "${OURS[@]}"; do rm -rf -- "${PREFIX:?}/$n"; done
}
if [ -f "$PREFIX/INSTALL-RECORD.tmp" ]; then
  echo "note: an earlier install into $PREFIX did not finish; removing what it left and starting again."
  remove_partial
elif [ -e "$PREFIX/venv" ]; then
  echo "error: $PREFIX already holds an installation; run its docket-uninstall or choose another prefix." >&2; exit 1
elif [ -e "$PREFIX" ] && [ -n "$(ls -A "$PREFIX" 2>/dev/null)" ]; then
  echo "error: $PREFIX is not empty; choose a new or empty folder." >&2; exit 1
fi

( cd "$HERE" && sha256sum --quiet -c SHA256SUMS ) || { echo "error: package checksum verification failed." >&2; exit 1; }

CREATED=0; [ -e "$PREFIX" ] || CREATED=1
mkdir -p "$PREFIX"
: > "$PREFIX/INSTALL-RECORD.tmp"
finished=0
on_exit() {
  [ "$finished" = 1 ] && return
  echo "error: the install did not finish; removing the partial copy in $PREFIX. It is safe to run install.sh again." >&2
  remove_partial
  if [ "$CREATED" = 1 ]; then rmdir "$PREFIX" 2>/dev/null || true; fi
}
trap on_exit EXIT
trap 'exit 1' INT TERM HUP
mkdir -p "$PREFIX"/{bin,lib,share,docs,models,voice}
"$PY" -m venv "$PREFIX/venv"
"$PREFIX/venv/bin/pip" install --quiet --disable-pip-version-check --no-index --only-binary=:all: --find-links "$HERE/wheelhouse" \
  -r "$HERE/requirements-lock.txt" docket
"$PREFIX/venv/bin/pip" check
# Make the environment movable: console scripts get a shebang that does not name this folder (the launchers do not use them
# either; they run `python -m docket`). pyvenv.cfg only names the system Python, so nothing else carries the prefix.
"$PREFIX/venv/bin/python" -I "$HERE/relocate-venv.py" "$PREFIX/venv/bin"
# OCR models into the environment so nothing is fetched from the network on first use.
if [ -n "$(ls -A "$HERE/models/rapidocr" 2>/dev/null)" ]; then
  OCRDIR="$("$PREFIX/venv/bin/python" -c 'import rapidocr, os; print(os.path.join(os.path.dirname(rapidocr.__file__), "models"))')"
  mkdir -p "$OCRDIR"; cp -a "$HERE/models/rapidocr/." "$OCRDIR/"
else
  echo "note: this package carries no OCR/Docling models; PDF import needs them (README-INSTALL.md)."
fi
cp -a "$HERE/models/hf" "$PREFIX/models/" 2>/dev/null || true

for b in docketd docket-cli docket-app docket-kivon docket-voice-rd; do
  if [ -f "$HERE/bin/$b" ]; then install -m 0755 "$HERE/bin/$b" "$PREFIX/bin/"; fi
done
install -m 0755 "$HERE"/launcher/docket "$HERE"/launcher/docket-desktop "$HERE"/launcher/docket-desktop-egui \
  "$HERE"/launcher/docket-daemon "$HERE"/launcher/docket-stop "$HERE"/launcher/docket-voice \
  "$HERE"/launcher/docket-provider "$HERE"/launcher/docket-obscura "$HERE"/launcher/docket-record-key "$PREFIX/bin/"
install -m 0644 "$HERE/launcher/docket-reaper.py" "$PREFIX/lib/docket-reaper.py"
install -m 0755 "$HERE/uninstall.sh" "$PREFIX/bin/docket-uninstall"
install -m 0644 "$HERE/launcher/docket-env.sh" "$PREFIX/lib/docket-env.sh"
install -m 0644 "$HERE/launcher/docket-snapshot.sh" "$PREFIX/lib/docket-snapshot.sh"
install -m 0644 "$HERE/share/docket.svg" "$HERE/share/kernel-settings.json" "$HERE/share/kivon.toml" "$HERE/share/keyring_key.py" "$PREFIX/share/"
[ ! -f "$HERE/share/gmail-client.json" ] || install -m 0644 "$HERE/share/gmail-client.json" "$PREFIX/share/"
[ ! -d "$HERE/share/voice" ] || cp -a "$HERE/share/voice/." "$PREFIX/voice/"
cp -a "$HERE/docs/." "$PREFIX/docs/"
[ ! -d "$HERE/share/obscura" ] || cp -a "$HERE/share/obscura" "$PREFIX/share/"
cp -a "$HERE/licenses" "$PREFIX/licenses"
cp "$HERE/MANIFEST.json" "$HERE/README-INSTALL.md" "$HERE/KNOWN-LIMITATIONS.md" "$HERE/PRIVACY.md" "$PREFIX/"

if [ "$MENU" = 1 ]; then
  APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"; mkdir -p "$APPS"
  # A .desktop file needs an absolute path; it is generated here, in the user's own folder, and removed by docket-uninstall.
  # Exec is parsed by the desktop, not a shell: quote the path (spaces), escape what the Desktop Entry rules reserve.
  EXEC="$("$PY" -I -c 'import re, sys; a = re.sub(r"([\\\"`$])", r"\\\1", sys.argv[1]).replace("%", "%%"); print("\"" + a.replace("\\", "\\\\") + "\"")' "$PREFIX/bin/docket-desktop")"
  printf '[Desktop Entry]\nType=Application\nName=Docket\nComment=Local document assistant\nExec=%s\nIcon=%s\nTerminal=false\nCategories=Office;Utility;\nX-Docket-Prefix=%s\n' "$EXEC" "$PREFIX/share/docket.svg" "$PREFIX" > "$APPS/docket.desktop"
  echo "menu $APPS/docket.desktop" >> "$PREFIX/INSTALL-RECORD.tmp"
  echo "Menu entry: $APPS/docket.desktop"
fi
if [ "$LINK" = 1 ]; then
  BINDIR="${XDG_BIN_HOME:-$HOME/.local/bin}"; mkdir -p "$BINDIR"
  for c in docket docket-desktop docket-daemon docket-stop docket-provider docket-obscura docket-record-key docket-uninstall; do
    # A link into another Docket installation is moved to this one (an upgrade); anything else is left alone.
    old=""; if [ -L "$BINDIR/$c" ]; then old="$(dirname "$(dirname "$(readlink "$BINDIR/$c")")")"; fi
    if [ -n "$old" ] && [ -f "$old/MANIFEST.json" ] && [ -f "$old/venv/pyvenv.cfg" ]; then
      rm -f "$BINDIR/$c"; echo "note: $BINDIR/$c now points here instead of $old (that copy is left installed)."
    elif [ -e "$BINDIR/$c" ] || [ -L "$BINDIR/$c" ]; then echo "note: $BINDIR/$c already exists; not replaced."; continue; fi
    ln -s "$PREFIX/bin/$c" "$BINDIR/$c" && echo "link $BINDIR/$c" >> "$PREFIX/INSTALL-RECORD.tmp"
  done
fi
if [ -n "$OBSCURA" ]; then "$PREFIX/bin/docket-obscura" install "$OBSCURA" || echo "warning: the optional page reader was not installed."; fi
mv "$PREFIX/INSTALL-RECORD.tmp" "$PREFIX/INSTALL-RECORD"
finished=1
echo "Installed to $PREFIX"
echo "Run:    $PREFIX/bin/docket-desktop     (needs a model server; see $PREFIX/docs/INFERENCE-CONFIG.md)"
echo "Check:  $PREFIX/bin/docket doctor"
echo "Model:  $PREFIX/bin/docket-provider show   (endpoint default http://127.0.0.1:11434; set-endpoint to change)"
echo "Remove: $PREFIX/bin/docket-uninstall   (your library is kept unless you ask otherwise)"
# Say plainly what works now. Reads files only: no model server is asked, nothing is downloaded.
echo "Ready now / needs models (details: $PREFIX/bin/docket models list; how to install: $PREFIX/docs/MODELS.md):"
DOCKET_PREFIX="$PREFIX" HF_HOME="$PREFIX/models/hf" VOICE_RD_ROOT="$PREFIX/voice" "$PREFIX/venv/bin/python" -m docket models list --brief --no-server 2>/dev/null \
  | grep -v "Answer questions" | sed 's/^/  /' || echo "  (could not be checked; run docket doctor)"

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
