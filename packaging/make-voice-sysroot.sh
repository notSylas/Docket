#!/usr/bin/env bash
# Recreates the voice runtime's build sysroot (headers + link stubs only) without root: unpacks three Ubuntu -dev packages into a
# scratch folder. Use the result as VOICE_SYSROOT for build-dev-preview.sh. Nothing is installed on the system.
#   DEBS=<dir with the .deb files>  packaging/make-voice-sysroot.sh <out dir>
# Get the packages once with:  (cd DEBS && apt-get download libasound2-dev libspeexdsp-dev libwebrtc-audio-processing-dev)
# (Ubuntu 24.04; versions recorded in services/voice/build/debs when present).
set -euo pipefail
OUT="${1:?usage: $0 OUTDIR}"; DEBS="${DEBS:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/services/voice/build/debs}"
shopt -s nullglob; d=("$DEBS"/libasound2-dev_*.deb "$DEBS"/libspeexdsp-dev_*.deb "$DEBS"/libwebrtc-audio-processing-dev_*.deb)
[ "${#d[@]}" -eq 3 ] || { echo "error: need the three -dev .deb files in $DEBS (see header)" >&2; exit 1; }
mkdir -p "$OUT"; for f in "${d[@]}"; do dpkg-deb -x "$f" "$OUT"; done
echo "$OUT"
