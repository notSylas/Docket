#!/usr/bin/env bash
# Founder start: Qwen4 with its picture projector (llama.cpp), the counting provider, a scratch Docket with the
# synthetic browser and picture reading, then the desktop. Test data only. Closing the window stops Docket.
#   research/m9-spectra/start.sh [image|ocr] [--no-app]      research/m9-spectra/start.sh stop
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; repo="$(cd "$here/../.." && pwd)"
data="${M9_DATA:-$HOME/docket-m9-scratch}"; port=11596; run="$data-provider"
stop() {
  "$repo/app/kernel.sh" stop --data "$data" >/dev/null 2>&1 || true
  if [ -f "$run/gate.pid" ]; then kill "$(cat "$run/gate.pid")" 2>/dev/null || true; rm -f "$run/gate.pid"; fi
  "$repo/research/m7-cognition2/llama.sh" stop >/dev/null 2>&1 || true
}
[ "${1:-}" = stop ] && { stop; echo "stopped"; exit 0; }
mode="${1:-image}"; mkdir -p "$run"
trap stop EXIT INT TERM
"$repo/research/m7-cognition2/llama.sh" start 8192 --fit-target 4300
DOCKET_GATE_CAPS='{"founder": 500}' python3 "$repo/app/inference/gate.py" "$port" "$run/ledger.jsonl" "$run/capture.jsonl" >"$run/gate.log" 2>&1 & echo $! > "$run/gate.pid"
for _ in $(seq 50); do curl -fsS -m 2 "http://127.0.0.1:$port/__state" >/dev/null 2>&1 && break; sleep 0.2; done
curl -fsS -m 5 -X POST "http://127.0.0.1:$port/__mode" -d '{"real": true, "category": "founder", "backend": "llamacpp", "upstream_model": "qwen4", "reasoning": "off"}' >/dev/null
KERNEL_MODEL_ADDR="127.0.0.1:$port" KERNEL_MODEL=qwen4 KERNEL_APPROVAL_TEST="${KERNEL_APPROVAL_TEST:-}" \
  "$repo/app/kernel.sh" start --data "$data" --sample --mail --web --actions --cognition --vision "$mode"
mkdir -p "$data/.kernel/records/portal-state"
[ -f "$data/.kernel/records/portal-state/visual.json" ] || echo '{}' > "$data/.kernel/records/portal-state/visual.json"
if [ "${2:-}" = --no-app ]; then echo "running; stop with: $0 stop"; trap - EXIT INT TERM; exit 0; fi
"$repo/app/kernel.sh" app --data "$data"
