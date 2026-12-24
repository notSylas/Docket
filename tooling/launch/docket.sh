#!/usr/bin/env bash
# Docket: the one supported way to start the product. Experimental; test data only.
#
#   ./docket start [options]   start the service and the desktop; closing the window stops everything
#   ./docket stop  [options]   stop what `start` started
#   ./docket status|diagnose   what is running and whether the pieces are there
#   ./docket config [--all]    the running service's effective configuration, its sources and findings (read only)
#   ./docket chat|voice        a terminal conversation, or the voice companion, against the running service
#   ./docket audio             list microphones and speakers (read only; records nothing)
#   ./docket version
#
#   --demo       made-up mail, portal, workspace, test applications and sample documents, with changes switched on
#                (each needs your approval). Without it: your conversation, documents you import, memory and reminders.
#   --qwen4      EXPERIMENTAL model (llama.cpp, with its picture projector) instead of the default qwen3:14b on Ollama.
#   --encrypt    seal conversations, memory, reminders, tasks and action records with a key in your desktop keyring.
#                Once used for a data folder it stays on.
#   --data DIR   default ~/docket-product (or ~/docket-demo with --demo). Never your real Docket library.
#   --ui NAME    egui (default, the fallback) or web: the experimental KIVON window (Tauri; needs `npm ci` in apps/desktop).
#   --no-app     leave the service running without a window.
set -uo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; repo="$(cd "$here/../.." && pwd)"
VERSION="0.11.0-experimental"
die() { echo "docket: $*" >&2; exit 1; }
cmd="${1:-help}"; shift || true
demo=0; qwen4=0; encrypt=0; data=""; noapp=0; ui=egui; rest=()
while [ $# -gt 0 ]; do case "$1" in
  --demo) demo=1; shift ;; --qwen4) qwen4=1; shift ;; --encrypt) encrypt=1; shift ;; --data) data="${2:-}"; [ -n "$data" ] || die "--data needs a folder"; shift 2 ;;
  --ui) ui="${2:-}"; shift 2 ;; --no-app) noapp=1; shift ;; *) rest+=("$1"); shift ;; esac; done
case "$ui" in egui|web) export KERNEL_UI="$ui" ;; *) die "--ui must be egui or web" ;; esac
if [ -z "$data" ]; then data="$HOME/docket-product"; [ "$demo" = 1 ] && data="$HOME/docket-demo"; fi
models="${QWEN4_DIR:-$HOME/docket-m7-models}"; llama="${LLAMA_SERVER:-$HOME/docket-m7-llama/bin/llama-server}"
run_qwen="${XDG_RUNTIME_DIR:-/tmp}/docket-qwen4"
# The way the service was started decides how it is stopped.
used_qwen4() { [ -f "$data/.kernel/model" ] && [ "$(cat "$data/.kernel/model")" = qwen4 ]; }
stop() {
  if used_qwen4; then "$repo/services/inference/qwen4.sh" stop --data "$data"; else "$here/kernel.sh" stop --data "$data"; fi
}
have() { if eval "$2" >/dev/null 2>&1; then echo "  ok       $1"; else echo "  MISSING  $1${3:+  ($3)}"; missing=1; fi; }
diagnose() {
  missing=0
  echo "Docket $VERSION"
  echo "Required:"
  have "Ollama on 127.0.0.1:11434" "curl -fsS -m 3 http://127.0.0.1:11434/api/tags" "start Ollama"
  for m in qwen3:14b qwen3-embedding:0.6b; do have "model $m" "ollama show $m" "ollama pull $m"; done
  have "document worker environment" "test -x '${DOCKET_WORKER_PYTHON:-$repo/services/document-worker/.venv-worker/bin/python}'"
  have "Rust toolchain (to build)" "command -v cargo"
  have "curl" "command -v curl"
  echo "For --demo:"
  have "browser environment" "test -x '$repo/services/browser-worker/.venv/bin/python'" "services/browser-worker/README.md"
  have "bubblewrap sandbox" "command -v bwrap"
  have "private display (Xvfb)" "test -x '$repo/services/visual-worker/vendor/usr/bin/Xvfb'" "../Docket-Research/research/m91-spectra-completion/DISPLAY_FEASIBILITY.md"
  have "picture text reader (RapidOCR)" "'$repo/services/document-worker/.venv/bin/python' -c 'import rapidocr'"
  echo "For --qwen4:"
  have "llama-server" "test -x '$llama'"
  have "Qwen4 weights" "ls '$models'/Qwen4-35B-A3B-*00001-of-00002.gguf"
  have "Qwen4 picture projector" "test -f '$models/mmproj-Qwen4-35B-A3B-BF16.gguf'"
  echo "For voice:"
  have "voice runtime built" "test -x '$repo/services/voice/runtime/target/release/docket-voice-rd'"
  have "speech models" "test -d '$repo/services/voice/models'"
  echo "For --encrypt:"
  have "desktop keyring" "busctl --user list | grep -q org.freedesktop.secrets" "a running Secret Service"
  have "system python with secretstorage" "/usr/bin/python3 -c 'import secretstorage'"
  echo "Machine:"
  for card in /sys/class/drm/card*/device; do
    [ -f "$card/mem_info_vram_total" ] && awk -v u="$(cat "$card/mem_info_vram_used")" '{printf "  GPU      %.1f GB of %.1f GB video memory in use\n", u/1073741824, $1/1073741824}' "$card/mem_info_vram_total"
  done
  command -v nvidia-smi >/dev/null && nvidia-smi --query-gpu=name,memory.total,memory.used --format=csv,noheader | sed 's/^/  GPU      /'
  awk '/MemAvailable/{printf "  RAM      %.1f GB available\n", $2/1048576}' /proc/meminfo
  return "$missing"
}
case "$cmd" in
help|-h|--help) sed -n 2,21p "$0"; exit 0 ;;
version) echo "$VERSION ($(git -C "$repo" rev-parse --short HEAD 2>/dev/null || echo unknown))"; exit 0 ;;
diagnose) diagnose; exit $? ;;
audio)
  echo "Microphones:"; pactl list short sources | awk -F'\t' '$2 !~ /monitor$/ {print "  " $2}'
  echo "Speakers:"; pactl list short sinks | awk -F'\t' '{print "  " $2}'
  command -v wpctl >/dev/null && { echo "Default input  $(wpctl get-volume @DEFAULT_AUDIO_SOURCE@)"; echo "Default output $(wpctl get-volume @DEFAULT_AUDIO_SINK@)"; }
  echo "Choose devices in the desktop's voice menu, or: ./docket voice --mic NAME --speaker NAME"; exit 0 ;;
status)
  "$here/kernel.sh" status --data "$data"
  [ -f "$run_qwen/llama.pid" ] && kill -0 "$(cat "$run_qwen/llama.pid")" 2>/dev/null && echo "Qwen4 server: running (pid $(cat "$run_qwen/llama.pid"))"
  exit 0 ;;
stop) stop; exit $? ;;
config) exec "$here/kernel.sh" config --data "$data" "${rest[@]}" ;;
chat) exec "$here/kernel.sh" chat --data "$data" ;;
voice) exec "$here/kernel.sh" voice --data "$data" "${rest[@]}" ;;
start) ;;
*) die "unknown command '$cmd' (./docket help)" ;;
esac
[ ${#rest[@]} -eq 0 ] || die "unknown option '${rest[0]}'"
curl -fsS -m 3 http://127.0.0.1:11434/api/tags >/dev/null 2>&1 || die "Ollama is not answering on 127.0.0.1:11434 (./docket diagnose)"
args=(start --data "$data")
[ "$encrypt" = 1 ] && args+=(--encrypt)
[ -n "${KERNEL_CAP:-}" ] && args+=(--cap "$KERNEL_CAP")   # evaluation only: refuse generations beyond this
if [ "$demo" = 1 ]; then
  args+=(--sample --mail --web --actions --workspace)
  # Pictures: Qwen4 is given the picture itself; the default model reads text taken off it.
  [ -x "$repo/services/visual-worker/vendor/usr/bin/Xvfb" ] && desk=1 || desk=0
  if [ "$qwen4" = 1 ]; then args+=(--vision image); else args+=(--vision ocr); fi
  [ "$desk" = 1 ] && args+=(--desk)
else
  args+=(--cognition)
fi
kernel() { if [ "$qwen4" = 1 ]; then "$repo/services/inference/qwen4.sh" "$@"; else "$here/kernel.sh" "$@"; fi; }
if [ "$qwen4" = 1 ]; then
  [ -x "$llama" ] && ls "$models"/Qwen4-35B-A3B-*00001-of-00002.gguf >/dev/null 2>&1 || die "Qwen4 is not installed (./docket diagnose)"
fi
# A partial start leaves nothing behind.
kernel "${args[@]}" || { [ "$qwen4" = 1 ] && kernel stop --data "$data" >/dev/null 2>&1; "$here/kernel.sh" stop --data "$data" >/dev/null 2>&1; die "it did not start"; }
if [ "$qwen4" = 1 ]; then echo qwen4 > "$data/.kernel/model"; else echo default > "$data/.kernel/model"; fi
if [ "$demo" = 1 ]; then
  mkdir -p "$data/.kernel/records/portal-state" "$data/workspace/data"
  [ -f "$data/.kernel/records/portal-state/visual.json" ] || echo '{}' > "$data/.kernel/records/portal-state/visual.json"
  [ -f "$data/workspace/data/pump-record.md" ] || printf '# Pump Station 4\nStatus: Commissioning\nDeadline:\nLead: Nadia Rahman\n## Figures\nJune: 120\nJuly: 340\n## History\n3 May: seals replaced by Tomas Berg\n## Notes\nValve B sticks when cold.\n' > "$data/workspace/data/pump-record.md"
fi
if [ "$noapp" = 1 ]; then echo "docket: running. Stop with: ./docket stop --data $data"; exit 0; fi
trap 'stop >/dev/null 2>&1' EXIT
trap 'exit 0' INT TERM
"$here/kernel.sh" app --data "$data"
