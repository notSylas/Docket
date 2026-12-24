#!/bin/bash
# EXPERIMENTAL: the tooling/launch/kernel.sh commands with every generation going to Qwen4 on llama.cpp (loopback only).
#   services/inference/qwen4.sh up|start --data DIR [kernel.sh options]     services/inference/qwen4.sh stop --data DIR
# Needs Ollama for embeddings, the built llama-server (LLAMA_SERVER) and the model files in ~/docket-m7-models.
set -u
here="$(cd "$(dirname "$0")" && pwd)"; repo="$(cd "$here/../.." && pwd)"
run="${XDG_RUNTIME_DIR:-/tmp}/docket-qwen4"; mkdir -p -m 700 "$run"
started() { sed 's/^.*) //' "/proc/$1/stat" 2>/dev/null | awk '$1!="Z" && $1!="X" {print $20}'; }
down() {
  local p s
  [ -f "$run/adapter.pid" ] && read -r p s < "$run/adapter.pid" && [ -n "$s" ] && [ "$(started "$p")" = "$s" ] && kill "$p" 2>/dev/null
  rm -f "$run/adapter.pid" "$run/owner"; "$here/llama.sh" stop
}
cmd="${1:-help}"
# The library the servers were started for: stopping another library leaves them running.
data=; prev=; for a in "$@"; do [ "$prev" = --data ] && data="$(realpath -m "$a")"; prev="$a"; done
case "$cmd" in
  stop) "$repo/tooling/launch/kernel.sh" "$@"
        if [ -f "$run/owner" ] && [ "$(cat "$run/owner")" != "$data" ]; then
          echo "the model server belongs to another library; left running" >&2; exit 0
        fi
        down; exit ;;
  up|start) ;;
  *) sed -n 2,4p "$0"; exit 0 ;;
esac
curl -s -m 1 http://127.0.0.1:11599/__state >/dev/null && { echo "port 11599 is already in use; stop what holds it first" >&2; exit 1; }
# 4.3 GB of the card is left free for the embedding model and speech.
# The projector lets it look at pictures; without it the server refuses them.
projector="${QWEN4_DIR:-$HOME/docket-m7-models}/mmproj-Qwen4-35B-A3B-BF16.gguf"
vision=(); [ -f "$projector" ] && vision=(--mmproj "$projector")
"$here/llama.sh" start 8192 --fit-target 4300 "${vision[@]}" || exit 1
printf '%s\n' "$data" > "$run/owner"
setsid python3 "$here/gate.py" 11599 "$run/requests.jsonl" /dev/null --serve >"$run/adapter.log" 2>&1 & echo "$! $(started $!)" > "$run/adapter.pid"
for _ in $(seq 50); do curl -sf -m 1 http://127.0.0.1:11599/__state >/dev/null && break; sleep 0.1; done
[ "$cmd" = up ] && trap down EXIT
KERNEL_MODEL=qwen4 KERNEL_MODEL_ADDR=127.0.0.1:11599 "$repo/tooling/launch/kernel.sh" "$@" || { down; exit 1; }
