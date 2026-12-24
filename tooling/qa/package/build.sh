#!/usr/bin/env bash
# Builds the preview package from the committed HEAD of this checkout: tooling/qa/package/build.sh [REF]
# The build runs in a throwaway local clone, so uncommitted work of others neither enters the package nor stops the build.
# Offline (cargo, npm and pip use local caches and the recorded wheel folder). Every input can be overridden by environment.
set -euo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
BASE="${DOCKET_QA_ARTIFACTS:-/home/pc/Desktop/Rajdeep_Dev/Local_Agent/Artifacts/packages}"
PREVIEW="$BASE/docket-preview-2026-12-24"
export OUT="${OUT:-$PREVIEW/pkg}"
export PIP="${PIP:-/home/pc/Desktop/Rajdeep_Dev/Local_Agent/Docket/services/document-worker/.venv/bin/pip}"
export WHEEL_SOURCE="${WHEEL_SOURCE:-$PREVIEW/inputs/wheelhouse-src}"
export VOICE_SYSROOT="${VOICE_SYSROOT-$PREVIEW/inputs/voice-sysroot}"
export CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-/home/pc/Desktop/Rajdeep_Dev/Local_Agent/Artifacts/build-caches/product-target-qa-package}"
export WITH_MODELS="${WITH_MODELS:-0}" NAME_PREFIX="${NAME_PREFIX:-docket-linux}"
export OBSCURA_ARCHIVE="${OBSCURA_ARCHIVE:-$BASE/obscura/0f93485-docket1/docket-obscura-0.1.0-dev-0f93485-linux-x86_64.tar.gz}"
# A fixed clone path keeps cargo's incremental cache valid between builds.
SRC="${DOCKET_QA_BUILD_SRC:-$CARGO_TARGET_DIR/src}"
rm -rf "$SRC"; mkdir -p "$(dirname "$SRC")"; mkdir -p "$OUT"
git clone -q --local --no-checkout "$REPO" "$SRC"
git -C "$SRC" checkout -q --detach "$(git -C "$REPO" rev-parse "${1:-HEAD}")"
export LOCK="$SRC/packaging/requirements-lock-cpu.txt"
# An earlier archive of the same name but different content is set aside, not overwritten.
old="$OUT/$(basename "$OBSCURA_ARCHIVE")"
if [ -f "$old" ] && ! cmp -s "$old" "$OBSCURA_ARCHIVE"; then
  mkdir -p "$OUT/superseded"; mv "$old" "$old.sha256" "$OUT/superseded/"
fi
"$SRC/packaging/build-dev-preview.sh"
rm -rf "$SRC"
