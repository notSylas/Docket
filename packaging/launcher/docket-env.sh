# Sourced by every Docket launcher. Nothing here is written at install time: the prefix is found from the launcher's own
# location on every start, so the installed folder can be moved or renamed.
#
# Environment this file honours (all optional):
#   DOCKET_DATA_DIR          library folder (default ~/.local/share/docket)
#   DOCKET_ENCRYPT=1         seal conversations, memory, reminders and records with a key in the desktop keyring
#   DOCKET_SOCKET            service socket (default $XDG_RUNTIME_DIR/docket/docketd.sock)
#   OLLAMA_HOST / DOCKET_INFERENCE_HOST   model server (default http://127.0.0.1:11434); see docs/INFERENCE-CONFIG.md
#   DOCKET_GEN_MODEL / DOCKET_EMBED_MODEL   answer and search models (the built-in defaults are in docket/core/config.py)
#   DOCKET_REASONING         auto (default), off, low, medium or high
#   DOCKET_ALLOW_REMOTE_PLANNER=true   with DOCKET_ALLOW_REMOTE_INFERENCE, the conversation planner may use a remote server too
#   DOCKET_CONFIG_FILE       another settings file than <config>/docket/provider.env
#   <config>/docket/gmail-client.json   your own Google OAuth desktop client for Gmail (else <prefix>/share/gmail-client.json)
#   DOCKET_QUERY_EXECUTION   who answers document questions: rust (default), the service itself, or python, the worker.
#                            With rust, DOCKET_WORKER_LIFECYCLE defaults to on_demand: no worker runs until needed
#   DOCKET_SHARED_DAEMON=1   start the service for the whole session and leave it running when the window closes
#   DOCKET_SKIP_DOCTOR=1     skip the start-up diagnostics
#   DOCKET_PROFILE=core      documents only: voice, browser (and page reading) and computer control are disabled whatever
#                            else is set. Default `full`. Any other value stops the launcher.
#   HF_HOME                  document-analysis model cache (default <prefix>/models/hf)
#   DOCKET_NO_WINDOW=1       docket-desktop: supervise the service without opening the window (headless session, tests)
#   <config>/docket/provider.env   persistent provider settings (KEY=VALUE, allow-listed keys only), written by docket-provider;
#                            <config> is $XDG_CONFIG_HOME or ~/.config. Anything already in the environment wins.
docket_prefix() {
  local self; self="$(readlink -f "${BASH_SOURCE[1]:-$0}")"
  dirname "$(dirname "$self")"
}
PREFIX="${PREFIX:-$(docket_prefix)}"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/docket"
# Whatever Docket writes (library, logs, state) is its owner's alone.
umask 077
# Persistent provider settings. Parsed, never sourced: only these names are read, nothing in the file is executed.
docket_load_provider_env() {
  local f="${DOCKET_CONFIG_FILE:-}" k v
  [ -n "$f" ] || { [ "${DOCKET_ISOLATED:-}" = 1 ] || f="$CONFIG_DIR/provider.env"; }
  [ -n "$f" ] && [ -f "$f" ] || return 0
  while IFS='=' read -r k v || [ -n "$k" ]; do
    case "$k" in
      OLLAMA_HOST|DOCKET_INFERENCE_HOST|DOCKET_INFERENCE_PROVIDER|DOCKET_GEN_MODEL|DOCKET_EMBED_MODEL|DOCKET_REASONING|DOCKET_ALLOW_REMOTE_INFERENCE|DOCKET_ALLOW_INSECURE_REMOTE_INFERENCE|DOCKET_ALLOW_REMOTE_PLANNER|DOCKET_INFERENCE_AUTH_ENV|DOCKET_INFERENCE_AUTH_FILE|DOCKET_QUERY_EXECUTION|DOCKET_WORKER_LIFECYCLE|DOCKET_KERNEL_MODEL|DOCKET_KERNEL_MODEL_ADDR|DOCKET_KERNEL_EMBED|DOCKET_KERNEL_PAGEREAD|DOCKET_PROFILE|DOCKET_ENCRYPT) ;;
      *) continue ;;
    esac
    v="${v%\"}"; v="${v#\"}"
    [ -n "${!k:-}" ] || [ -z "$v" ] || export "$k=$v"
  done < "$f"
  return 0
}
docket_load_provider_env
export DOCKET_QUERY_EXECUTION="${DOCKET_QUERY_EXECUTION:-rust}"
[ "$DOCKET_QUERY_EXECUTION" = rust ] && export DOCKET_WORKER_LIFECYCLE="${DOCKET_WORKER_LIFECYCLE:-on_demand}"
# The core profile removes every switch of the optional capabilities. It runs after all of them have been set.
docket_apply_profile() {
  case "${DOCKET_PROFILE:-full}" in
    full) return 0 ;;
    core) ;;
    *) echo "docket: unknown DOCKET_PROFILE '${DOCKET_PROFILE}' (use full or core)." >&2; exit 2 ;;
  esac
  unset DOCKET_VOICE_BIN DOCKET_VOICE_LAUNCH DOCKET_VOICE_LOG DOCKET_VOICE_CONTROL
  unset DOCKET_KERNEL_WEB DOCKET_KERNEL_WEB_SITE DOCKET_KERNEL_WEB_HEADED DOCKET_KERNEL_WEB_SHOTS DOCKET_KERNEL_BROWSER
  unset DOCKET_KERNEL_VISION DOCKET_KERNEL_OCR DOCKET_KERNEL_DESK DOCKET_KERNEL_PAGEREAD_OBSCURA
  export DOCKET_KERNEL_PAGEREAD=off DOCKET_KERNEL_COMPUTER=off
}
# By name, not by path, for the helpers the service starts: the installation folder may hold a space.
export PATH="$PREFIX/venv/bin:$PREFIX/bin:$PATH"
export DOCKET_PREFIX="$PREFIX"
# Speech engines installed by `docket models install --profile voice` live in their own environment under the prefix.
if [ -z "${ORT_DYLIB_PATH:-}" ]; then
  for f in "${VOICE_RD_ROOT:-$PREFIX/voice}"/.venv/lib/python3*/site-packages/onnxruntime/capi/libonnxruntime.so*; do
    [ -f "$f" ] && export ORT_DYLIB_PATH="$f" && break
  done
fi
PY="$PREFIX/venv/bin/python"
export DOCKET_WORKER_CMD="${DOCKET_WORKER_CMD:-python -m docket worker}"
export DOCKETD_BIN="${DOCKETD_BIN:-$PREFIX/bin/docketd}"
[ -x "$PREFIX/bin/docket-voice-rd" ] && export DOCKET_VOICE_BIN="${DOCKET_VOICE_BIN:-$PREFIX/bin/docket-voice-rd}"
# Optional page reader (docket-obscura install): only the location is exported; reading pages stays off until
# DOCKET_KERNEL_PAGEREAD=on (docket-obscura enable).
[ -x "$PREFIX/libexec/obscura" ] && export DOCKET_KERNEL_PAGEREAD_OBSCURA="${DOCKET_KERNEL_PAGEREAD_OBSCURA:-$PREFIX/libexec/obscura}"
export HF_HOME="${HF_HOME:-$PREFIX/models/hf}"
export HF_HUB_OFFLINE="${HF_HUB_OFFLINE:-1}"
export DOCKET_DATA_DIR="${DOCKET_DATA_DIR:-$HOME/.local/share/docket}"
STATE="${XDG_STATE_HOME:-$HOME/.local/state}/docket"
if [ -z "${DOCKET_SOCKET:-}" ]; then
  if [ -n "${XDG_RUNTIME_DIR:-}" ]; then export DOCKET_SOCKET="$XDG_RUNTIME_DIR/docket/docketd.sock"
  else export DOCKET_SOCKET="$STATE/run/docketd.sock"; fi
fi
# The embedding tokenizer is a Hugging Face asset; without a local copy the importer would try the network, so say so plainly.
if [ -z "${DOCKET_EMBED_TOKENIZER:-}" ] && ! ls -d "$HF_HOME"/hub/models--Qwen--Qwen3-Embedding-0.6B >/dev/null 2>&1; then
  export DOCKET_EMBED_TOKENIZER=heuristic
fi

# Settings the intelligence kernel was qualified with (config/kernel-settings.json): exported as DOCKET_<NAME>, never over
# something the user already set.
docket_apply_kernel_settings() {
  local f="$PREFIX/share/kernel-settings.json"
  [ -f "$f" ] || return 0
  eval "$("$PY" -I - "$f" <<'PYE'
import json, shlex, sys, os
for k, v in json.load(open(sys.argv[1])).items():
    if v is None or k in ("data_dir", "embed_tokenizer"): continue
    name = "DOCKET_" + k.upper()
    if name in os.environ: continue
    v = str(v).lower() if isinstance(v, bool) else (json.dumps(v) if isinstance(v, (list, dict)) else str(v))
    print(f"export {name}={shlex.quote(v)}")
PYE
)"
}

# The agent kernel the desktop window talks to.
docket_kernel_env() {
  export DOCKET_KERNEL=on DOCKET_KERNEL_INTERPRET=on DOCKET_KERNEL_COGNITION=on
  export DOCKET_KERNEL_CONSENT_WINDOW="${DOCKET_KERNEL_CONSENT_WINDOW:-$PREFIX/bin/docket-kivon}"
  # The planner and memory search use the models chosen for answers and search, when the user chose others.
  [ -n "${DOCKET_GEN_MODEL:-}" ] && export DOCKET_KERNEL_MODEL="${DOCKET_KERNEL_MODEL:-$DOCKET_GEN_MODEL}"
  export DOCKET_KERNEL_EMBED="${DOCKET_KERNEL_EMBED:-${DOCKET_EMBED_MODEL:-qwen3-embedding:0.6b}}"
  export OLLAMA_HOST="${OLLAMA_HOST:-http://127.0.0.1:11434}"
  # The kernel's own model connection is loopback only (ip:port). Follow the configured server when that is a local address.
  if [ -z "${DOCKET_KERNEL_MODEL_ADDR:-}" ]; then
    local h="${DOCKET_INFERENCE_HOST:-$OLLAMA_HOST}"; h="${h#*://}"; h="${h%%/*}"
    case "$h" in 0.0.0.0*) h="127.0.0.1${h#0.0.0.0}" ;; esac
    case "$h" in localhost*) h="127.0.0.1${h#localhost}" ;; esac
    case "$h" in 127.*) case "$h" in *:*) ;; *) h="$h:11434" ;; esac; export DOCKET_KERNEL_MODEL_ADDR="$h" ;; esac
  fi
  # Memory embeddings use the same local server as the saved endpoint.
  if [ -z "${DOCKET_KERNEL_EMBED_ADDR:-}" ] && [ -n "${DOCKET_KERNEL_MODEL_ADDR:-}" ]; then
    export DOCKET_KERNEL_EMBED_ADDR="$DOCKET_KERNEL_MODEL_ADDR"
  fi
  docket_apply_kernel_settings
  # Gmail, read only, is offered when there is a Google OAuth desktop client file: the one already named, the person's
  # own, else the publisher's in the package. Not in the core profile, and a test run takes neither file nor keyring.
  if [ "${DOCKET_PROFILE:-full}" != core ] && [ "${DOCKET_ISOLATED:-}" != 1 ] && [ -z "${DOCKET_GMAIL_CLIENT:-}" ]; then
    local f
    for f in "$CONFIG_DIR/gmail-client.json" "$PREFIX/share/gmail-client.json"; do
      [ -f "$f" ] && { export DOCKET_GMAIL_CLIENT="$f"; break; }
    done
  fi
  if [ -n "${DOCKET_GMAIL_CLIENT:-}" ] && [ "${DOCKET_ISOLATED:-}" != 1 ]; then
    export DOCKET_GMAIL_KEYRING_CMD="${DOCKET_GMAIL_KEYRING_CMD:-docket-record-key --gmail}"
  fi
  # Encryption of conversations, memory, reminders and records is opt-in (docket-provider encrypt on) and stays on once used.
  if [ -f "$DOCKET_DATA_DIR/kernel/vault.check" ]; then export DOCKET_KERNEL_KEY_CMD="docket-record-key --existing"
  elif [ "${DOCKET_ENCRYPT:-}" = 1 ]; then export DOCKET_KERNEL_KEY_CMD="docket-record-key"; fi
  # Internet lookup is not part of this package (no search service or place list is shipped), so none is named and nothing
  # is sent. The service does lookups itself once DOCKET_LOOKUP_SEARXNG (and DOCKET_LOOKUP_GEONAMES for weather) are set.
  docket_apply_profile
}

docket_apply_profile

# A library made here is readable by its owner only. A folder that already existed keeps the permissions it was given,
# except the default location, which is Docket's own.
docket_private_data() {
  local new=0; [ -e "$DOCKET_DATA_DIR" ] || new=1
  mkdir -p "$DOCKET_DATA_DIR"
  [ -O "$DOCKET_DATA_DIR" ] || docket_fail "the library folder $DOCKET_DATA_DIR belongs to another user."
  if [ "$new" = 1 ] || [ "$DOCKET_DATA_DIR" = "$HOME/.local/share/docket" ]; then chmod 700 "$DOCKET_DATA_DIR" 2>/dev/null || true; fi
  local mode; mode="$(stat -c %a "$DOCKET_DATA_DIR")"
  if (( 8#$mode & 8#077 )); then
    echo "docket: warning: other users can open the library folder $DOCKET_DATA_DIR (mode $mode). Make it private with: chmod 700 '$DOCKET_DATA_DIR'" >&2
  fi
}
# Keep the last three logs: restarting after a crash must not erase what explains it.
docket_rotate_log() {
  local n
  for n in 2 1; do [ ! -f "$1.$n" ] || mv -f "$1.$n" "$1.$((n + 1))"; done
  [ ! -f "$1" ] || mv -f "$1" "$1.1"
}
# Started from the menu icon there is no terminal to read, so a failure to start is also shown on the desktop.
docket_fail() {
  echo "docket: $*" >&2
  if [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
    if command -v notify-send >/dev/null 2>&1; then notify-send -u critical -a Docket "Docket did not start" "$*" 2>/dev/null || true
    elif command -v zenity >/dev/null 2>&1; then zenity --error --no-markup --title="Docket did not start" --text="$*" >/dev/null 2>&1 & fi
  fi
  exit 1
}

# Ask the running service a question over its socket (no curl needed). Prints the body; exit status 0 only for HTTP 2xx.
docket_http() {  # METHOD PATH
  "$PY" -I - "$DOCKET_SOCKET" "$1" "$2" <<'PYH'
import http.client, socket, sys
class C(http.client.HTTPConnection):
    def __init__(self, path): super().__init__("localhost", timeout=3); self.path = path
    def connect(self): self.sock = socket.socket(socket.AF_UNIX); self.sock.settimeout(3); self.sock.connect(self.path)
try:
    c = C(sys.argv[1]); c.request(sys.argv[2], sys.argv[3]); r = c.getresponse(); body = r.read().decode("utf-8", "replace")
    print(body); sys.exit(0 if 200 <= r.status < 300 else 1)
except Exception:
    sys.exit(2)
PYH
}

# `docket doctor --brief`: print what needs attention, keep a copy, and show a desktop notice when something blocks.
docket_startup_diagnostics() {
  [ "${DOCKET_SKIP_DOCTOR:-0}" = 1 ] && return 0
  mkdir -p "$STATE"
  local out="$STATE/startup-diagnostics.txt" rc=0
  timeout 60 "$PY" -m docket doctor --brief >"$out" 2>&1 || rc=$?
  if [ -s "$out" ]; then
    echo "docket: start-up checks (full list: docket doctor):" >&2
    sed 's/^/  /' "$out" >&2
  fi
  if [ "$rc" -ne 0 ]; then
    echo "docket: something needs fixing before answers can work (details above, saved in $out)." >&2
    if [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ] && command -v notify-send >/dev/null 2>&1; then
      notify-send -a Docket "Docket needs attention" "$(grep -m3 -E '^(BLOCK|  Fix)' "$out" | tr '\n' ' ')" 2>/dev/null || true
    fi
  fi
  return 0
}

# Process-lifetime guard for a service this launcher owns. A small helper (lib/docket-reaper.py) outlives the launcher; when the
# launcher or the service dies, however abruptly (SIGKILL included), it ends the service and everything that descended from it
# (document worker, window, helpers), then removes the socket and pid file and exits itself.
docket_start_reaper() {  # LAUNCHER_PID SERVICE_PID
  [ -f "$PREFIX/lib/docket-reaper.py" ] || return 0
  setsid "$PY" -I "$PREFIX/lib/docket-reaper.py" --launcher "$1" --service "$2" --socket "$DOCKET_SOCKET" --pidfile "$STATE/daemon.pid" \
    </dev/null >/dev/null 2>&1 &
  REAPER_PID=$!
}
