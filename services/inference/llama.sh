#!/bin/bash
# usage: llama.sh start CTX [extra llama-server options] | stop — Qwen4 on loopback 127.0.0.1:11601, offline.
M=${QWEN4_DIR:-$HOME/docket-m7-models}; W=${LLAMA_RUN:-${XDG_RUNTIME_DIR:-/tmp}/docket-qwen4}; mkdir -p "$W"
BIN=${LLAMA_SERVER:-$HOME/docket-m7-llama/bin/llama-server}; PID=$W/llama.pid; LOG=$W/llama.log
# The pid file holds "pid starttime": a number the system has since given to another process is never signalled.
started() { sed 's/^.*) //' "/proc/$1/stat" 2>/dev/null | awk '$1!="Z" && $1!="X" {print $20}'; }
ours() { local p s; [ -f "$PID" ] && read -r p s < "$PID" && [ -n "$s" ] && [ "$(started "$p")" = "$s" ] && echo "$p"; }
if [ "$1" = stop ]; then
  if p=$(ours); then
    kill "$p" 2>/dev/null; for _ in $(seq 100); do [ -n "$(ours)" ] || break; sleep 0.2; done
  fi
  rm -f "$PID"; exit 0
fi
ctx=$2; shift 2
[ -n "$(ours)" ] && { echo "already running"; exit 1; }
t=$(date +%s.%N)
export LD_LIBRARY_PATH="$(dirname "$BIN")${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
setsid $BIN -m $M/Qwen4-35B-A3B-GSQ-RCO-IQ3_XXS-00001-of-00002.gguf --ple $M/Qwen4-35B-A3B-ngram-Q8_0.gguf -c $ctx -np 1 \
  --host 127.0.0.1 --port 11601 --offline --jinja --cache-ram 0 --alias qwen4 "$@" > $LOG 2>&1 & echo "$! $(started $!)" > "$PID"
for _ in $(seq 900); do curl -sf -m 2 http://127.0.0.1:11601/health >/dev/null && break; kill -0 $! 2>/dev/null || { echo "server exited"; tail -20 $LOG; exit 1; }; sleep 0.2; done
echo "ready in $(echo "$(date +%s.%N) - $t" | bc) s"
