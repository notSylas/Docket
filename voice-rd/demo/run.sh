#!/usr/bin/env bash
# Voice-driven Docket demonstration against the SCRATCH library (never your own).
#   demo/run.sh                      push-to-talk
#   demo/run.sh --source finance     restrict scope (chosen here, never by voice)
#   demo/run.sh --hands-free --mic D07            listens continuously; m = mute
#   demo/run.sh --os-echo-cancel --hands-free     experimental, unvalidated on loudspeakers
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"; vr="$here/.."
. "$here/scratch-env.sh"
[ -f "$DOCKET_DATA_DIR/docket.sqlite3" ] || bash "$here/make-library.sh"
( cd "$vr/runtime" && . ./env.sh && cargo build --release -q )
CARGO_TARGET_DIR="$vr/build/docketd-target" cargo build --release -q --manifest-path "$vr/../app/Cargo.toml" -p docketd
"$vr/build/docketd-target/release/docketd" > "$vr/data/docketd.log" 2>&1 &
daemon=$!
trap 'kill $daemon 2>/dev/null || true; wait $daemon 2>/dev/null || true' EXIT
for _ in $(seq 100); do [ -S "$DOCKET_SOCKET" ] && break; sleep 0.1; done
mkdir -p "$vr/sessions"
"$vr/runtime/target/release/docket-voice-rd" talk --log "$vr/sessions/demo.jsonl" "$@"
