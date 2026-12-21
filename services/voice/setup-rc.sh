#!/usr/bin/env bash
# KIVON release candidate: rebuild what is derived, then check everything against the manifest. Offline; installs nothing
# system-wide. Weights and virtual environments are never committed; `verify` says which one differs.
#   voice-rd/setup-rc.sh build      GPU whisper.cpp (ROCm, separate build directory) and the quantised turbo model
#   voice-rd/setup-rc.sh manifest   write voice-rd/RC_MANIFEST.json from what is on this machine
#   voice-rd/setup-rc.sh verify     compare this machine with the manifest (default)
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
w="$here/build/whisper.cpp"; m="$here/models/whisper"
case "${1:-verify}" in
build)
  [ -d "$w" ] || { echo "setup: whisper.cpp sources are missing at $w" >&2; exit 1; }
  cmake -S "$w" -B "$w/build-hip" -DCMAKE_BUILD_TYPE=Release -DGGML_HIP=ON -DCMAKE_PREFIX_PATH=/opt/rocm \
        -DCMAKE_HIP_ARCHITECTURES="${HIP_ARCH:-gfx1201}" -DCMAKE_HIP_COMPILER=/opt/rocm/llvm/bin/clang++ -DWHISPER_BUILD_TESTS=OFF >/dev/null
  cmake --build "$w/build-hip" -j "$(($(nproc)/2))" --target whisper-server whisper-cli whisper-quantize
  if [ ! -f "$m/ggml-large-v3-turbo-q5_0.bin" ]; then
    "$w/build-hip/bin/whisper-quantize" "$m/ggml-large-v3-turbo.bin" "$m/ggml-large-v3-turbo-q5_0.bin" q5_0 >/dev/null
  fi
  (cd "$here/runtime" && . ./env.sh && cargo build --release --offline -q)
  echo "setup: built. Check with: voice-rd/setup-rc.sh verify" ;;
manifest|verify)
  exec python3 "$here/tools/rc_manifest.py" "${1:-verify}" ;;
*) echo "usage: setup-rc.sh [build|manifest|verify]" >&2; exit 2 ;;
esac
