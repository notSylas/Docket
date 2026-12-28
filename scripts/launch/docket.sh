#!/usr/bin/env bash
# Docket: the one supported way to start the product. Experimental; test data only.
#
#   ./docket start [options]   start the service and the desktop; closing the window stops everything
#   ./docket stop  [options]   stop what `start` started (every library it started, unless --data names one)
#   ./docket status|diagnose   what is running and whether the pieces are there
#   ./docket config [--all]    the running service's effective configuration, its sources and findings (read only)
#   ./docket chat|voice        a terminal conversation, or the voice companion, against the running service
#   ./docket audio             list microphones and speakers (read only; records nothing)
#   ./docket backup [DEST]     save documents, imported files, conversations, memory and reminders (new folder or .zip)
#   ./docket restore SRC [--force]   put a backup back; the current library is kept beside it. Close the window first.
#                              Both use the library the window last opened, or --data DIR. Folders need no Python;
#                              .zip archives do (DOCKET_BACKUP_EXECUTION=python uses Python for everything).
#   ./docket key export|import|delete   the key behind --encrypt: keep a recovery copy, put it back, remove it
#   ./docket version
#
#   --demo       made-up mail, portal, workspace, test applications and sample documents, with changes switched on
#                (each needs your approval). Without it: your conversation, documents you import, memory and reminders.
#   --pages      read web addresses you type, in the sandbox (needs a built Obscura). Without --demo only.
#   --qwen4      EXPERIMENTAL model (llama.cpp, with its picture projector) instead of the configured model on Ollama.
#   --encrypt    seal conversations, memory, reminders, tasks and action records with a key in your desktop keyring.
#                Once used for a data folder it stays on.
#   --data DIR   default ~/docket-product (or ~/docket-demo with --demo). Never your real Docket library.
#                Starting without --demo also makes the `docket` command work on this library.
#   --ui NAME    egui (default, the fallback) or web: the experimental KIVON window (Tauri; needs `npm ci` in frontend).
#   --no-build   start what is already built (no cargo or npm)
#   --gmail-client FILE [--gmail-account ADDRESS]  allow Gmail, read only, from your OAuth desktop client file (without
#                the flag: <config>/docket/gmail-client.json, if there is one)
#   --no-app     leave the service running without a window.
#   --python-query  document questions are answered by the Python worker, as before. By default the Rust service answers
#                them itself and the Python worker starts only when something needs it. Importing DOCX, PDF, HTML or mail uses Python.
#   --ollama URL        model server (default: OLLAMA_HOST, else http://127.0.0.1:11434)
#   --model NAME        answer and planner model (default: the saved choice, else the built-in default)
#   --embed-model NAME  search model (default: the saved choice; a library keeps the one it was indexed with)
#   --allow-remote      permit a model server that is not this machine: questions and document passages are sent to it
set -uo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; repo="$(cd "$here/../.." && pwd)"
VERSION="0.11.0-experimental"
die() { echo "docket: $*" >&2; exit 1; }
cmd="${1:-help}"; shift || true
# As started, for a restart the window asks for: the saved choices are then read afresh.
restart_env="$(export -p)"; restart_args=("$cmd" "$@")
demo=0; qwen4=0; encrypt=0; pages=0; data=""; noapp=0; ui=egui; rest=(); gmail=()
while [ $# -gt 0 ]; do case "$1" in
  --demo) demo=1; shift ;; --qwen4) qwen4=1; shift ;; --encrypt) encrypt=1; shift ;; --pages) pages=1; shift ;; --data) data="${2:-}"; [ -n "$data" ] || die "--data needs a folder"; shift 2 ;;
  --ui) ui="${2:-}"; shift 2 ;; --no-app) noapp=1; shift ;; --no-build) export KERNEL_BUILD=0; shift ;;
  --gmail-client|--gmail-account) [ -n "${2:-}" ] || die "$1 needs a value"; gmail+=("$1" "$2"); shift 2 ;; --rust-query) export KERNEL_QUERY_EXECUTION=rust; shift ;; --python-query) export KERNEL_QUERY_EXECUTION=python; shift ;;
  --ollama) [ -n "${2:-}" ] || die "--ollama needs an address"; export KERNEL_INFERENCE_HOST="$2"; shift 2 ;;
  --model) [ -n "${2:-}" ] || die "--model needs a name"; export KERNEL_GEN_MODEL="$2"; shift 2 ;;
  --embed-model) [ -n "${2:-}" ] || die "--embed-model needs a name"; export KERNEL_EMBED_MODEL="$2"; shift 2 ;;
  --allow-remote) export KERNEL_ALLOW_REMOTE_INFERENCE=true; shift ;; *) rest+=("$1"); shift ;; esac; done
case "$ui" in egui|web) export KERNEL_UI="$ui" ;; *) die "--ui must be egui or web" ;; esac
# Where the window's library is recorded for the `docket` command (docket.core.config.default_data_dir).
pointer="${XDG_CONFIG_HOME:-$HOME/.config}/docket/library"
# Libraries `start` has started, so that `stop` finds them.
started="${XDG_STATE_HOME:-$HOME/.local/state}/docket/started"
named=0; [ -z "$data" ] || named=1
if [ -z "$data" ]; then
  data="$HOME/docket-product"
  case "$cmd" in backup|restore) [ -s "$pointer" ] && [ -d "$(cat "$pointer")" ] && data="$(cat "$pointer")" ;; esac
  [ "$demo" = 1 ] && data="$HOME/docket-demo"
fi
data="$(realpath -m "$data")"
. "$here/inference.sh"
. "$repo/packaging/launcher/docket-snapshot.sh"
docket_load_config   # the saved model and server choices; options and the environment come first
models="${QWEN4_DIR:-$HOME/docket-m7-models}"; llama="${LLAMA_SERVER:-$HOME/docket-m7-llama/bin/llama-server}"
run_qwen="${XDG_RUNTIME_DIR:-/tmp}/docket-qwen4"
# The way the service was started decides how it is stopped.
used_qwen4() { [ -f "$data/.kernel/model" ] && [ "$(cat "$data/.kernel/model")" = qwen4 ]; }
stop_all() {
  local d any=0
  while IFS= read -r d; do
    case "$("$here/kernel.sh" status --data "$d" 2>/dev/null)" in *": running"*) echo "docket: stopping $d"; data="$d"; stop; any=1 ;; esac
  done < <({ printf '%s\n' "$HOME/docket-product" "$HOME/docket-demo" "$data"; cat "$started" 2>/dev/null; } | awk 'NF && !seen[$0]++')
  [ "$any" = 1 ] || echo "not running"
}
stop() {
  if used_qwen4; then "$repo/agent/inference/qwen4.sh" stop --data "$data"; else "$here/kernel.sh" stop --data "$data"; fi
}
have() { if eval "$2" >/dev/null 2>&1; then echo "  ok       $1"; else echo "  MISSING  $1${3:+  ($3)}"; missing=1; fi; }
diagnose() {
  missing=0
  echo "Docket $VERSION"
  echo "Required:"
  local url tags m full py
  url="$(docket_configured_url)"
  have "model server at $url" "docket_model_answers '$url'" "start Ollama, or --ollama URL"
  tags="$(curl -fsS -m 5 "$url/api/tags" 2>/dev/null)"   # asked of that server, not of the local `ollama` program
  for m in "${KERNEL_GEN_MODEL:-${DOCKET_GEN_MODEL:-$DOCKET_DEFAULT_GEN_MODEL}}" "${KERNEL_EMBED_MODEL:-${DOCKET_EMBED_MODEL:-$DOCKET_DEFAULT_EMBED_MODEL}}"; do
    case "$m" in *:*) full="$m" ;; *) full="$m:latest" ;; esac
    have "model $m" 'grep -qF "\"$full\"" <<<"$tags"' "ollama pull $m"
  done
  py="${DOCKET_WORKER_PYTHON:-$repo/.venv-docket/bin/python}"
  [ -x "$py" ] || py="${DOCKET_WORKER_PYTHON:-$repo/agent/python/.venv-worker/bin/python}"
  have "document worker environment" 'test -x "$py"' "scripts/launch/make-venv.sh"
  have "PDFium (PDF tables)" 'if [ -n "${DOCKET_PDFIUM_LIB:-}" ]; then test -f "$DOCKET_PDFIUM_LIB"; else compgen -G "${py%/bin/*}/lib/python3*/site-packages/pypdfium2_raw/libpdfium.so"; fi' "DOCKET_PDFIUM_LIB"
  have "Rust toolchain (to build)" "command -v cargo"
  have "curl" "command -v curl"
  echo "For --demo:"
  have "browser environment" "test -x '$repo/browser/.venv/bin/python'" "browser/README.md"
  have "bubblewrap sandbox" "command -v bwrap"
  have "private display (Xvfb)" "test -x '$repo/computer-control/visual/vendor/usr/bin/Xvfb'" "computer-control/visual/vendor"
  have "picture text reader (RapidOCR)" "'$repo/agent/python/.venv/bin/python' -c 'import rapidocr'"
  echo "For --qwen4:"
  have "llama-server" "test -x '$llama'"
  have "Qwen4 weights" "ls '$models'/Qwen4-35B-A3B-*00001-of-00002.gguf"
  have "Qwen4 picture projector" "test -f '$models/mmproj-Qwen4-35B-A3B-BF16.gguf'"
  echo "For voice:"
  have "voice runtime built" "test -x '$repo/voice/runtime/target/release/docket-voice-rd'"
  have "speech models" "test -d '$repo/voice/models'"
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
help|-h|--help) sed -n '2,/^set /{/^set /!p}' "$0"; exit 0 ;;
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
stop) if [ "$named" = 1 ] || [ "$demo" = 1 ]; then stop; else stop_all; fi; exit $? ;;
key)
  case "${rest[0]:-}" in
    export|import|delete) exec /usr/bin/python3 "$repo/scripts/keyring_key.py" "--${rest[0]}" "${rest[@]:1}" ;;
    *) die "use: ./docket key export|import|delete" ;;
  esac ;;
backup|restore)
  # Folder snapshots are made and restored by the Rust service binary, once one is built; Python does .zip archives, and
  # everything with DOCKET_BACKUP_EXECUTION=python. The binary is asked only if it has the subcommand: an older one
  # would ignore it and start as the service.
  bin="${CARGO_TARGET_DIR:-$repo/target}/release/docketd"
  if docket_native_snapshot "$cmd" "${rest[@]}" && grep -qs "docketd library-backup" "$bin"; then
    exec "$bin" "library-$cmd" --data "$data" "${rest[@]}"
  fi
  py="${DOCKET_WORKER_PYTHON:-$repo/.venv-docket/bin/python}"
  [ -x "$py" ] || py="${DOCKET_WORKER_PYTHON:-$repo/agent/python/.venv-worker/bin/python}"
  [ -x "$py" ] || die "no Python environment (scripts/launch/make-venv.sh)"
  DOCKET_DATA_DIR="$data" PYTHONPATH="$repo/agent/python/src" exec "$py" -m docket "$cmd" "${rest[@]}" ;;
config) exec "$here/kernel.sh" config --data "$data" "${rest[@]}" ;;
chat) exec "$here/kernel.sh" chat --data "$data" ;;
voice) exec "$here/kernel.sh" voice --data "$data" "${rest[@]}" ;;
start) ;;
*) die "unknown command '$cmd' (./docket help)" ;;
esac
[ ${#rest[@]} -eq 0 ] || die "unknown option '${rest[0]}'"
# Stopping "what a failed start left" must never stop a service that was already there.
state="$("$here/kernel.sh" status --data "$data" 2>/dev/null)"   # captured: a pipe into grep -q fails under pipefail
# Started again while the window is in the tray: bring it back.
win="${CARGO_TARGET_DIR:-$repo/desktop/tauri/target}/release/docket-kivon"
case "$state" in *": running"*)
  if [ "$ui" = web ] && [ -S "$data/.kernel/kivon-window.sock" ] && [ -x "$win" ]; then DOCKET_SOCKET="$data/.kernel/d.sock" exec "$win" --show; fi ;;
esac
case "$state" in *": running"*) die "already running for $data (open it from the Kivon icon at the top of the screen, or ./docket stop --data $data)" ;; esac
[ "$qwen4" = 1 ] && [ -n "${KERNEL_GEN_MODEL:-}" ] && die "--model and --qwen4 name two different models"
[ "$qwen4" = 1 ] && [ -n "${KERNEL_INFERENCE_HOST:-}" ] && die "--qwen4 runs its own server; --ollama cannot be combined with it"
args=(start --data "$data")
[ "$encrypt" = 1 ] && args+=(--encrypt)
[ "$pages" = 1 ] && args+=(--pages)
args+=("${gmail[@]}")
[ -n "${KERNEL_CAP:-}" ] && args+=(--cap "$KERNEL_CAP")   # evaluation only: refuse generations beyond this
if [ "$demo" = 1 ]; then
  [ "$pages" = 0 ] || die "--pages cannot be combined with --demo"
  args+=(--sample --mail --web --actions --workspace)
  # Pictures: Qwen4 is given the picture itself; the default model reads text taken off it.
  [ -x "$repo/computer-control/visual/vendor/usr/bin/Xvfb" ] && desk=1 || desk=0
  if [ "$qwen4" = 1 ]; then args+=(--vision image); else args+=(--vision ocr); fi
  [ "$desk" = 1 ] && args+=(--desk)
else
  args+=(--cognition)
fi
kernel() { if [ "$qwen4" = 1 ]; then "$repo/agent/inference/qwen4.sh" "$@"; else "$here/kernel.sh" "$@"; fi; }
if [ "$qwen4" = 1 ]; then
  [ -x "$llama" ] && ls "$models"/Qwen4-35B-A3B-*00001-of-00002.gguf >/dev/null 2>&1 || die "Qwen4 is not installed (./docket diagnose)"
fi
# A partial start leaves nothing behind.
kernel "${args[@]}" || { [ "$qwen4" = 1 ] && kernel stop --data "$data" >/dev/null 2>&1; "$here/kernel.sh" stop --data "$data" >/dev/null 2>&1; die "it did not start"; }
if [ "$qwen4" = 1 ]; then echo qwen4 > "$data/.kernel/model"; else echo default > "$data/.kernel/model"; fi
case "$data/" in
  /tmp/*|"$(realpath -m "${TMPDIR:-/tmp}")"/*) ;;
  *) mkdir -p "$(dirname "$started")" && { grep -qxF "$data" "$started" 2>/dev/null || printf '%s\n' "$data" >> "$started"; } ;;
esac
[ "$encrypt" != 1 ] || echo "docket: encryption is on. Keep a recovery copy of the key: ./docket key export"
# One library for the window and the `docket` command. Demo and temporary folders are not recorded.
if [ "$demo" = 0 ]; then
  case "$data/" in
    /tmp/*|"$(realpath -m "${TMPDIR:-/tmp}")"/*) ;;
    *) mkdir -p "$(dirname "$pointer")" && printf '%s\n' "$data" > "$pointer"
       echo "docket: library $data (the \`docket\` command uses it too)"
       other="${XDG_DATA_HOME:-$HOME/.local/share}/docket"
       [ ! -f "$other/docket.sqlite3" ] || echo "docket: an older library is still at $other, untouched. To use it: DOCKET_DATA_DIR=$other docket ..." ;;
  esac
fi
if [ "$demo" = 1 ]; then
  mkdir -p "$data/.kernel/records/portal-state" "$data/workspace/data"
  [ -f "$data/.kernel/records/portal-state/visual.json" ] || echo '{}' > "$data/.kernel/records/portal-state/visual.json"
  [ -f "$data/workspace/data/pump-record.md" ] || printf '# Pump Station 4\nStatus: Commissioning\nDeadline:\nLead: Nadia Rahman\n## Figures\nJune: 120\nJuly: 340\n## History\n3 May: seals replaced by Tomas Berg\n## Notes\nValve B sticks when cold.\n' > "$data/workspace/data/pump-record.md"
fi
if [ "$noapp" = 1 ]; then echo "docket: running. Stop with: ./docket stop --data $data"; exit 0; fi
trap 'stop >/dev/null 2>&1' EXIT
trap 'exit 0' INT TERM
"$here/kernel.sh" app --data "$data"
rc=$?
if [ -f "$data/.kernel/restart" ]; then
  rm -f "$data/.kernel/restart"
  stop >/dev/null 2>&1; trap - EXIT
  exec env -i "$BASH" -c 'eval "$1"; shift; exec "$0" "$@"' "$here/docket.sh" "$restart_env" "${restart_args[@]}"
fi
exit $rc
