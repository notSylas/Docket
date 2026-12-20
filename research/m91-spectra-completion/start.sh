#!/usr/bin/env bash
# M9.1 start: Qwen4 WITH its picture projector (llama.cpp), the counting provider, a scratch Docket with the synthetic
# browser, the record viewer on its own virtual display, then the desktop. Test data only. Closing the window stops it.
#   research/m91-spectra-completion/start.sh [--no-app]      research/m91-spectra-completion/start.sh stop
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; repo="$(cd "$here/../.." && pwd)"
data="${M91_DATA:-$HOME/docket-m91-scratch}"; port=11597; run="$data-provider"
projector="${QWEN4_DIR:-$HOME/docket-m7-models}/mmproj-Qwen4-35B-A3B-BF16.gguf"
stop() {
  "$repo/app/kernel.sh" stop --data "$data" >/dev/null 2>&1 || true
  if [ -f "$run/gate.pid" ]; then kill "$(cat "$run/gate.pid")" 2>/dev/null || true; rm -f "$run/gate.pid"; fi
  "$repo/research/m7-cognition2/llama.sh" stop >/dev/null 2>&1 || true
}
[ "${1:-}" = stop ] && { stop; echo "stopped"; exit 0; }
[ -f "$projector" ] || { echo "projector missing: $projector" >&2; exit 1; }
mkdir -p "$run"
trap stop EXIT INT TERM
"$repo/research/m7-cognition2/llama.sh" start 8192 --fit-target 4300 --mmproj "$projector"
DOCKET_GATE_CAPS='{"founder": 500}' python3 "$repo/app/inference/gate.py" "$port" "$run/ledger.jsonl" "$run/capture.jsonl" >"$run/gate.log" 2>&1 & echo $! > "$run/gate.pid"
for _ in $(seq 50); do curl -fsS -m 2 "http://127.0.0.1:$port/__state" >/dev/null 2>&1 && break; sleep 0.2; done
curl -fsS -m 5 -X POST "http://127.0.0.1:$port/__mode" -d '{"real": true, "category": "founder", "backend": "llamacpp", "upstream_model": "qwen4", "reasoning": "off"}' >/dev/null
KERNEL_MODEL_ADDR="127.0.0.1:$port" KERNEL_MODEL=qwen4 \
  "$repo/app/kernel.sh" start --data "$data" --sample --mail --web --actions --workspace --vision image --desk
mkdir -p "$data/.kernel/records/portal-state" "$data/workspace/data"
[ -f "$data/.kernel/records/portal-state/visual.json" ] || echo '{}' > "$data/.kernel/records/portal-state/visual.json"
[ -f "$data/workspace/data/pump-record.md" ] || printf '# Pump Station 4\nStatus: Commissioning\nDeadline:\nLead: Nadia Rahman\n## Figures\nJune: 120\nJuly: 340\n## History\n3 May: seals replaced by Tomas Berg\n## Notes\nValve B sticks when cold.\n' > "$data/workspace/data/pump-record.md"
if [ "${1:-}" = --no-app ]; then echo "running; stop with: $0 stop"; trap - EXIT INT TERM; exit 0; fi
"$repo/app/kernel.sh" app --data "$data"
