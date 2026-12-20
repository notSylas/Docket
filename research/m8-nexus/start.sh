#!/bin/bash
# EXPERIMENTAL: the app/kernel.sh commands with every generation going to Qwen4 on llama.cpp (loopback only).
#   research/m8-nexus/start.sh up|start --data DIR [kernel.sh options]     research/m8-nexus/start.sh stop --data DIR
# Needs Ollama for embeddings, the built llama-server (LLAMA_SERVER) and the model files in ~/docket-m7-models.
set -u
here="$(cd "$(dirname "$0")" && pwd)"; repo="$(cd "$here/../.." && pwd)"; m7="$repo/research/m7-cognition2"
run="${XDG_RUNTIME_DIR:-/tmp}/docket-qwen4"; mkdir -p -m 700 "$run"
down() { [ -f "$run/adapter.pid" ] && kill "$(cat "$run/adapter.pid")" 2>/dev/null; rm -f "$run/adapter.pid"; "$m7/llama.sh" stop; }
cmd="${1:-help}"
case "$cmd" in
  stop) "$repo/app/kernel.sh" "$@"; down; exit ;;
  up|start) ;;
  *) sed -n 2,4p "$0"; exit 0 ;;
esac
curl -s -m 1 http://127.0.0.1:11599/__state >/dev/null && { echo "port 11599 is already in use; stop what holds it first" >&2; exit 1; }
# 4.3 GB of the card is left free for the embedding model and speech.
"$m7/llama.sh" start 8192 --fit-target 4300 || exit 1
setsid python3 "$here/gate.py" 11599 "$run/requests.jsonl" /dev/null --serve >"$run/adapter.log" 2>&1 & echo $! > "$run/adapter.pid"
for _ in $(seq 50); do curl -sf -m 1 http://127.0.0.1:11599/__state >/dev/null && break; sleep 0.1; done
[ "$cmd" = up ] && trap down EXIT
KERNEL_MODEL=qwen4 KERNEL_MODEL_ADDR=127.0.0.1:11599 "$repo/app/kernel.sh" "$@" || { down; exit 1; }
