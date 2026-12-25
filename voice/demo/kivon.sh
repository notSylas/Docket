#!/usr/bin/env bash
# KIVON demonstration against the SCRATCH library (never your own).
#   demo/kivon.sh type  [--mode private|connected|hybrid] ["question" ...]
#   demo/kivon.sh voice [--mode ...] [extra runtime options, e.g. --mic D07 --no-wake]
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"; vr="$here/.."
. "$here/scratch-env.sh"
what="${1:-type}"; shift || true
mode=private; wake=on; rest=()
while [ $# -gt 0 ]; do
  case "$1" in
    --mode) mode="$2"; shift 2 ;;
    --no-wake) wake=off; shift ;;
    *) rest+=("$1"); shift ;;
  esac
done
[ -f "$DOCKET_DATA_DIR/docket.sqlite3" ] || bash "$here/make-library.sh"
CARGO_TARGET_DIR="$vr/build/docketd-target" cargo build --release -q --manifest-path "$vr/../Cargo.toml" -p docketd
[ "$what" = voice ] && ( cd "$vr/runtime" && . ./env.sh && cargo build --release -q )
pids=()
trap 'for p in "${pids[@]}"; do kill "$p" 2>/dev/null || true; done; wait 2>/dev/null || true' EXIT
[ "$mode" = private ] || "$vr/kivon/searxng.sh" start || echo "search service did not start; web answers will say so"
mkdir -p "$vr/data/kivon" "$vr/sessions"
"$vr/build/docketd-target/release/docketd" > "$vr/data/docketd.log" 2>&1 & pids+=($!)
for _ in $(seq 100); do [ -S "$DOCKET_SOCKET" ] && break; sleep 0.1; done
sock="$vr/data/kivon/kivon.sock"
rm -f "$sock"
(cd "$vr" && exec .venv-kivon/bin/python -m kivon.gateway --socket "$sock" --docketd "$DOCKET_SOCKET" --mode "$mode" \
   --log "$vr/sessions/routes.jsonl") 2> "$vr/data/kivon/gateway.log" & pids+=($!)
for _ in $(seq 100); do [ -S "$sock" ] && break; sleep 0.1; done
if [ "$what" = serve ]; then echo "$sock"; wait
elif [ "$what" = type ]; then
  cd "$vr" && .venv-kivon/bin/python -m kivon.cli --socket "$sock" ${rest[@]+"${rest[@]}"}
else
  cfg() { "$vr/.venv-kivon/bin/python" -c "import tomllib,sys;c=tomllib.load(open('$vr/kivon/kivon.toml','rb'));print(c[sys.argv[1]][sys.argv[2]])" "$1" "$2"; }
  "$vr/runtime/target/release/docket-voice-rd" talk --answerer docket --log "$vr/sessions/kivon.jsonl" --socket "$sock" --hands-free \
    --assistant "$(cfg identity name)" --tts "$(cfg identity voice_engine)" --voice "$(cfg identity voice)" \
    --wake "$wake" --wake-names "$("$vr/.venv-kivon/bin/python" -c "import tomllib;print(','.join(tomllib.load(open('$vr/kivon/kivon.toml','rb'))['identity']['wake_names']))")" --sleep-after "$(cfg conversation sleep_after_s)" ${rest[@]+"${rest[@]}"}
fi
