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
# The -dev packages link their .so stubs to runtime files that live in the runtime packages: point them at the system ones
# (libasound2t64, libspeexdsp1, libwebrtc-audio-processing1; Ubuntu 24.04 install them with apt as the user, see README-INSTALL.md).
L="$OUT/usr/lib/x86_64-linux-gnu"; SYS="${SYSTEM_LIBDIR:-/usr/lib/x86_64-linux-gnu}"
for pair in libasound.so:libasound.so.2 libspeexdsp.so:libspeexdsp.so.1 libwebrtc_audio_processing.so:libwebrtc_audio_processing.so.1; do
  ln -sfn "$SYS/${pair##*:}" "$L/${pair%%:*}"
  [ -e "$SYS/${pair##*:}" ] || echo "warning: $SYS/${pair##*:} not found; linking will fail until its runtime package is present." >&2
done
echo "$OUT"
