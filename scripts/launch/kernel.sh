#!/usr/bin/env bash
# EXPERIMENTAL: Docket's read-only agent kernel inside docketd, shared by desktop, voice and terminal. No KIVON gateway,
# web or writes. Scratch data only.
#   scripts/launch/kernel.sh up    [--data DIR] [--sample]                              one command: daemon and desktop; start voice from
#                                                                            the app ("Voice: off" -> "Start listening")
#   scripts/launch/kernel.sh start [--data DIR] [--sample] [--cap N] [--gen-log FILE]   start docketd with the kernel
#   scripts/launch/kernel.sh chat  [--data DIR]                                         talk to it (Ctrl-C cancels a question)
#   scripts/launch/kernel.sh ask   [--data DIR] "question" ...                          one conversation, scripted
#   scripts/launch/kernel.sh app   [--data DIR]                                         the desktop app on the kernel path
#   scripts/launch/kernel.sh voice [--data DIR] [--mic ID] [--tts E --voice V] [--rate N] [--no-wake] [--barge-in]   voice companion
#   scripts/launch/kernel.sh status | stop | gens  [--data DIR]
#   scripts/launch/kernel.sh config [--data DIR] [--all]                                what the running service is configured to do (read only; secrets replaced)
#   Model server (start, up): OLLAMA_HOST (or DOCKET_INFERENCE_HOST), default http://127.0.0.1:11434. A server that is not
#     this machine needs KERNEL_ALLOW_REMOTE_INFERENCE=true (document text leaves this machine). Models: DOCKET_GEN_MODEL,
#     DOCKET_EMBED_MODEL, DOCKET_REASONING; all also saved in <config>/docket/provider.env. KERNEL_QUERY_EXECUTION=rust answers document questions in the service, without the Python worker.
#   --encrypt: seal conversations, memory, reminders, tasks and action records with a key kept in the desktop keyring.
#   --mail (with up or start): add the SIMULATED mailbox and an isolated local page view; no real account exists
#   --gmail-client FILE [--gmail-account ADDRESS]: allow Gmail, read only, from this OAuth desktop client file; without
#     the flag, <config>/docket/gmail-client.json if there is one, else Gmail is off. Nothing connects until you choose
#     Connect in the app; the sign-in is then kept in the desktop keyring.
#   --web [--site studio|clinic] [--show-browser]: the controlled browser, in a sandbox with no network, over a synthetic
#     portal. --show-browser makes its window visible. Without --web the browser tools do not exist.
#   --vision ocr|image (with --web; off by default): let it look at pictures of the test application it opened, never your
#     screen. ocr: the model reads text taken off the picture. image: the model is given the picture and must support it.
#   --desk (with --vision and --workspace): a record viewer on its own virtual display, inside a sandbox without network.
#     "open the X record in the record viewer". Needs Xvfb in computer-control/visual/vendor.
#   --cognition: one semantic resolver reads each request (M6.5). Without it the earlier planner is used.
#   --actions: changes to the simulated mailbox and, with --web, the test portal. Each needs approval in the desktop.
#   --workspace: a NEW synthetic scratch workspace in DIR/workspace and two sandboxed test applications (implies
#     --cognition). Without --actions it can only be read. Experimental; never your own folders.
set -uo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; repo="$(cd "$here/../.." && pwd)"
SETTINGS="$repo/config/kernel-settings.json"
# Worker interpreter: DOCKET_WORKER_PYTHON, else the project's own environment (scripts/launch/make-venv.sh), else the linked one.
if [ -z "${DOCKET_WORKER_PYTHON:-}" ] && [ -x "$repo/.venv-docket/bin/python" ]; then DOCKET_WORKER_PYTHON="$repo/.venv-docket/bin/python"; fi
PY="${DOCKET_WORKER_PYTHON:-$repo/agent/python/.venv-worker/bin/python}"
case "$PY" in /*) ;; */*) PY="$PWD/$PY" ;; *) PY="$(command -v "$PY" || echo "$PY")" ;; esac   # PDFium is located from this path
. "$here/inference.sh"
docket_load_config
. "$here/build.sh"
target="$(realpath -m "${CARGO_TARGET_DIR:-$repo/target}")"
web_target="$(realpath -m "${CARGO_TARGET_DIR:-$repo/desktop/tauri/target}")"
REAL_LIB="${XDG_DATA_HOME:-$HOME/.local/share}/docket"
die() { echo "kernel: $*" >&2; exit 1; }
# KERNEL_UI=web (set by `docket.sh --ui web`) uses the KIVON window. DOCKET_* variables are cleared below, so the choice
# deliberately travels under another name.
web_bin="$web_target/release/docket-kivon"
app_bin() { if [ -n "${KERNEL_APP_BIN:-${DOCKET_APP_BIN:-}}" ]; then echo "${KERNEL_APP_BIN:-$DOCKET_APP_BIN}"; elif [ "${KERNEL_UI:-egui}" = web ]; then echo "$web_bin"; else echo "$target/release/docket-app"; fi; }
# The page is built again only when something it is made from is newer than it.
page_is_current() {
  local made="$repo/frontend/dist/index.html"
  [ -f "$made" ] && [ -z "$(find "$repo/frontend" -path "$repo/frontend/node_modules" -prune -o -path "$repo/frontend/dist" -prune -o -type f -newer "$made" -print -quit)" ]
}
build_web() {
  if ! page_is_current; then
    [ -d "$repo/frontend/node_modules" ] || die "web window: run \`npm ci\` in frontend first"
    (cd "$repo/frontend" && npm run -s build >/dev/null) || die "web window: the page did not build"
  fi
  (cd "$repo/desktop/tauri" && cargo build --release --offline -q) || die "web window: cargo build failed"
}
cmd="${1:-help}"; shift || true
profile="${DOCKET_PROFILE:-full}"; case "$profile" in full|core) ;; *) echo "kernel: unknown DOCKET_PROFILE '$profile' (use full or core)" >&2; exit 2 ;; esac
data="${KERNEL_DATA:-$HOME/docket-kernel-scratch}"; sample=0; cap=""; genlog=""; mail=0; rest=(); gmail=""; gaccount=""
web=0; site=studio; show=0; acts=0; cog=0; wsp=0; mic=""; speaker=""; encrypt=0; tts=""; vname=""; rate=""; wake=on; barge=0; vision=""; desk=0; pages=0
while [ $# -gt 0 ]; do case "$1" in
  --data) data="$2"; shift 2 ;; --mic) mic="$2"; shift 2 ;; --speaker) speaker="$2"; shift 2 ;; --tts) tts="$2"; shift 2 ;; --voice) vname="$2"; shift 2 ;;
  --rate) rate="$2"; shift 2 ;; --no-wake) wake=off; shift ;; --barge-in) barge=1; shift ;; --proactivity) shift 2 ;;
  --encrypt) encrypt=1; shift ;; --sample) sample=1; shift ;; --mail) mail=1; shift ;; --web) web=1; shift ;; --site) site="$2"; shift 2 ;; --show-browser) show=1; shift ;; --vision) vision="$2"; shift 2 ;; --desk) desk=1; shift ;; --actions) acts=1; shift ;; --pages) pages=1; shift ;; --cognition) cog=1; shift ;; --workspace) wsp=1; cog=1; shift ;; --cap) cap="$2"; shift 2 ;; --gmail-client) gmail="$(realpath -m "$2")"; shift 2 ;; --gmail-account) gaccount="$2"; shift 2 ;; --gen-log) genlog="$2"; shift 2 ;;
  *) rest+=("$1"); shift ;; esac; done
data="$(realpath -m "$data")"; st="$data/.kernel"; sock="$st/d.sock"
# The core profile has no voice, browser (or pictures of it) and no computer control (DOCKET_KERNEL_COMPUTER is cleared below).
if [ "$profile" = core ] && { [ "$web" = 1 ] || [ -n "$vision" ] || [ "$desk" = 1 ] || [ "$cmd" = voice ] || [ "$cmd" = voices ]; }; then
  die "voice and browser are disabled by DOCKET_PROFILE=core"; fi
case "$data/" in "$(realpath -m "$REAL_LIB")"/*) die "refusing: $data is the real Docket library." ;; esac
[ "$data" = "$(realpath -m "$HOME")" ] && die "refusing: pick a dedicated scratch directory, not your home."
if [ -e "$data" ] && [ -n "$(ls -A "$data" 2>/dev/null)" ] && [ ! -f "$data/.docket-kernel-scratch" ]; then
  die "refusing: $data is not empty and is not a kernel scratch directory."; fi
# A pid file outlives a killed service, and the number is later given to something else: only a docketd is ever signalled.
alive() {
  local pid argv0=""
  [ -f "$st/docketd.pid" ] && pid="$(cat "$st/docketd.pid")" && kill -0 "$pid" 2>/dev/null || return 1
  { IFS= read -r -d '' argv0 < "/proc/$pid/cmdline"; } 2>/dev/null
  [ "${argv0##*/}" = docketd ]
}
cli="$target/release/docket-cli"       # the Rust terminal client (agent/cli), built by `start`
client() { [ -x "$cli" ] || die "the terminal client is not built; start the service first"; "$cli" "$1" --socket "$sock" "${@:2}"; }
# Keep the last three logs: restarting after a crash must not erase what explains it.
rotate() { local n; for n in 2 1; do [ ! -f "$1.$n" ] || mv -f "$1.$n" "$1.$((n + 1))"; done; [ ! -f "$1" ] || mv -f "$1" "$1.1"; }
# The web search container that a lookup started during this session is stopped with the service. One that was already
# running before it is left alone.
stop_search() {
  local at
  [ "${DOCKET_ISOLATED:-}" != 1 ] && command -v docker >/dev/null 2>&1 || return 0
  at="$(timeout 10 docker inspect -f '{{if .State.Running}}{{.State.StartedAt}}{{end}}' kivon-searxng 2>/dev/null)"
  [ -n "$at" ] && [ "$(date -d "$at" +%s 2>/dev/null || echo 0)" -ge "$(stat -c %Y "$1")" ] || return 0
  timeout 30 docker stop kivon-searxng >/dev/null 2>&1 || true
}
# The app starts and stops the voice companion itself, through this script; typed and spoken turns share the kernel's
# current conversation.
run_app() {
  mkdir -p "$data/.alpha"      # the app keeps the voice preferences here
  # With actions on, the service starts the window, so that it holds the approval channel. Wait here until it is closed.
  if curl -fsS --unix-socket "$sock" http://localhost/v1/kernel/approver 2>/dev/null | grep -q '"available":true'; then
    curl -fsS --unix-socket "$sock" -X POST http://localhost/v1/kernel/approver >/dev/null || die "could not open the approval window"
    while curl -fsS --unix-socket "$sock" http://localhost/v1/kernel/approver 2>/dev/null | grep -q '"open":true'; do sleep 1; done
    return
  fi
  local bin; bin="$(app_bin)"
  DOCKET_SOCKET="$sock" DOCKET_KERNEL_CLIENT=1 DOCKET_ALPHA_BANNER="Experimental agent kernel (test data only)" DOCKET_DEFAULT_VOICE="supertonic F1" \
    DOCKET_VOICE_LOG="$st/voice.jsonl" DOCKET_VOICE_CONTROL="$st/voice.cmd" DOCKET_VOICE_LAUNCH="$here/kernel.sh" DOCKET_ALPHA_DATA="$data" "$bin"
}
case "$cmd" in
help|-h|--help) sed -n 2,25p "$0"; exit 0 ;;
status) alive && { echo "docketd with kernel: running (pid $(cat "$st/docketd.pid"))"; client status; } || echo "stopped"; exit 0 ;;
gens) wc -l < "$(cat "$st/genlog" 2>/dev/null)" 2>/dev/null || echo 0; exit 0 ;;
stop)
  alive || { echo "not running"; exit 0; }
  stop_search "$st/docketd.pid"
  kill "$(cat "$st/docketd.pid")"; for _ in $(seq 150); do alive || break; sleep 0.1; done
  alive && die "docketd did not exit (pid $(cat "$st/docketd.pid"))"; rm -f "$st/docketd.pid"; echo "stopped"; exit 0 ;;
config) alive || die "not running; start it first"
  client config "${rest[@]}"; exit $? ;;
chat) alive || die "not running; start it first"; client chat; exit $? ;;
ask) alive || die "not running; start it first"; client chat "${rest[@]}"; exit $? ;;
app) alive || die "not running; start it first"; run_app; exit $? ;;
up) alive && { run_app; exit $?; }
  args=(start --data "$data"); [ "$sample" = 1 ] && args+=(--sample); [ "$mail" = 1 ] && args+=(--mail); [ -n "$cap" ] && args+=(--cap "$cap"); [ -n "$genlog" ] && args+=(--gen-log "$genlog")
  [ -n "$gmail" ] && args+=(--gmail-client "$gmail"); [ -n "$gaccount" ] && args+=(--gmail-account "$gaccount")
  [ "$web" = 1 ] && args+=(--web --site "$site"); [ "$show" = 1 ] && args+=(--show-browser)
  [ -n "$vision" ] && args+=(--vision "$vision")
  [ "$desk" = 1 ] && args+=(--desk)
  [ "$acts" = 1 ] && args+=(--actions)
  [ "$cog" = 1 ] && args+=(--cognition)
  [ "$pages" = 1 ] && args+=(--pages)
  [ "$wsp" = 1 ] && args+=(--workspace)
  [ "$encrypt" = 1 ] && args+=(--encrypt)
  "$here/kernel.sh" "${args[@]}" || exit 1
  trap '"$here/kernel.sh" stop --data "$data" >/dev/null' EXIT; trap 'exit 0' INT TERM
  run_app; exit $? ;;
diag) [ -s "$st/voice.jsonl" ] || die "no voice log yet"; exec python3 "$repo/voice/tools/voice_diag.py" "$st/voice.jsonl" ;;
voices) exec "$here/alpha.sh" voices "${rest[@]}" --data "$data" ;;
voice) alive || die "not running; start it first"
  vr="$repo/voice"; bin="$vr/runtime/target/release/docket-voice-rd"; [ -x "$bin" ] || die "voice runtime not built"
  cfg() { "$vr/.venv-kivon/bin/python" -c "import tomllib,sys;c=tomllib.load(open('$vr/kivon/kivon.toml','rb'));v=c[sys.argv[1]][sys.argv[2]];print(','.join(v) if isinstance(v,list) else v)" "$1" "$2"; }
  : > "$st/voice.jsonl"; : > "$st/voice.cmd"
  bargeopts=(); [ "$barge" = 1 ] && { bargeopts=(--barge-in --aec speex); echo "kernel: barge-in is experimental; use headphones if it cuts itself off." >&2; }
  cd "$vr/runtime" && . ./env.sh
  exec "$bin" talk --answerer kernel --socket "$sock" --log "$st/voice.jsonl" --control "$st/voice.cmd" --partials on --hands-free \
     --assistant "$(cfg identity name)" --tts "${tts:-supertonic}" --voice "${vname:-F1}" --wake "$wake" --wake-names "$(cfg identity wake_names)" \
     --sleep-after "$(cfg conversation sleep_after_s)" ${rate:+--rate "$rate"} ${mic:+--mic "$mic"} ${speaker:+--speaker "$speaker"} ${DOCKET_VOICE_PREVIEW:+--stream-stt "$DOCKET_VOICE_PREVIEW"} "${bargeopts[@]}" ;;
start) ;;
*) die "unknown command '$cmd'" ;;
esac

[ -e "$data" ] || mkdir -p -m 700 "$data"   # a new library is private to its owner
mkdir -p "$data" "$st"; chmod 700 "$st"; touch "$data/.docket-kernel-scratch"
alive && die "already running for $data"
[ -x "$PY" ] || die "worker python missing: $PY (create it with scripts/launch/make-venv.sh)"
# The service splits the helper commands on spaces, so these paths must not hold one.
case "$repo$PY" in *[[:space:]]*) die "move this checkout (and its Python environment) to a folder whose path has no spaces: $repo" ;; esac
# A Unix socket path has a fixed limit, and the service's own message about it does not name the folder.
[ "$(printf %s "$sock" | wc -c)" -le 107 ] || die "the data folder path is too long for a socket ($sock); use a shorter --data"
# Where the models are, decided before the DOCKET_* variables are cleared.
config_file="$(docket_config_file)"
[ -n "$config_file" ] || config_file=/dev/null   # isolated: the service, too, reads no saved file
allow_remote="${KERNEL_ALLOW_REMOTE_INFERENCE:-}"; allow_insecure="${KERNEL_ALLOW_INSECURE_REMOTE_INFERENCE:-}"; allow_planner=""
[ -n "$allow_remote" ] || ! docket_opted_in DOCKET_ALLOW_REMOTE_INFERENCE || allow_remote=true
[ -n "$allow_insecure" ] || ! docket_opted_in DOCKET_ALLOW_INSECURE_REMOTE_INFERENCE || allow_insecure=true
# The planner's own opt-in may also come from the shell: it does nothing without the remote-inference one.
! docket_truthy "${DOCKET_ALLOW_REMOTE_PLANNER:-$(docket_config_value DOCKET_ALLOW_REMOTE_PLANNER)}" || allow_planner=true
reasoning="${DOCKET_REASONING:-}"; provider_kind="${DOCKET_INFERENCE_PROVIDER:-}"
planner_model="${KERNEL_MODEL:-${DOCKET_KERNEL_MODEL:-}}"
model_url="$(docket_configured_url)"
model_addr="$(docket_loopback_addr "$model_url")"
if [ -z "$model_addr" ] && [ "$allow_remote" != true ]; then
  die "the model server $model_url is not this machine; document text would leave it. Allow that with ./docket start --allow-remote (or KERNEL_ALLOW_REMOTE_INFERENCE=true), or unset OLLAMA_HOST/DOCKET_INFERENCE_HOST"
fi
case "$model_url" in http://*)
  [ -n "$model_addr" ] || [ "$allow_insecure" = true ] || die "$model_url is remote and not encrypted; use https, or set KERNEL_ALLOW_INSECURE_REMOTE_INFERENCE=true" ;;
esac
gen_model="${KERNEL_GEN_MODEL:-${DOCKET_GEN_MODEL:-}}"; embed_model="${KERNEL_EMBED_MODEL:-${DOCKET_EMBED_MODEL:-}}"
pdfium="${DOCKET_PDFIUM_LIB:-}"; auth_env="${DOCKET_INFERENCE_AUTH_ENV:-}"; auth_file="${DOCKET_INFERENCE_AUTH_FILE:-}"
[ -z "$pdfium" ] || [ -f "$pdfium" ] || die "DOCKET_PDFIUM_LIB names no file: $pdfium"
# A model server that is down stops answers, not the application: saved conversations, documents and settings stay usable,
# and the service reaches the server again once it is up.
model_up=1
docket_model_answers "$model_url" || { model_up=0; echo "kernel: WARNING: no model server answers at $model_url. Starting without it: questions and imports fail until it is up (start Ollama, or name another with --ollama URL / OLLAMA_HOST)." >&2; }
[ "$model_up" = 1 ] || [ "$sample" = 0 ] || die "--sample imports documents, which needs the model server at $model_url"
if [ -z "$model_addr" ]; then
  echo "kernel: REMOTE model server $model_url: document questions and retrieved passages leave this machine." >&2
  if [ "$allow_planner" = true ] && [ "$allow_remote" = true ]; then
    echo "kernel: the conversation planner may use it too (conversation, memory and mail text leave this machine); memory search stays here." >&2
  else
    echo "kernel: the conversation planner and memory search stay on this machine and use 127.0.0.1:11434." >&2
    docket_model_answers http://127.0.0.1:11434 || echo "kernel: WARNING: nothing answers on 127.0.0.1:11434, so the chat window cannot plan a request." >&2
  fi
fi
if [ "${KERNEL_BUILD:-1}" = 0 ]; then
  [ -x "$target/release/docketd" ] && [ -x "$cli" ] && [ -x "$(app_bin)" ] || die "--no-build: nothing built yet; start once without it"
else
  echo "building (offline, release)..." >&2
  protoc="$(docket_system_protoc)"; [ -z "$protoc" ] || export PROTOC="$protoc"
  read -ra build_args <<< "$(docket_build_args "${KERNEL_UI:-egui}" "$protoc")"
  (cd "$repo" && cargo build --release --offline -q "${build_args[@]}") || die "cargo build failed (a fresh clone needs \`cargo fetch\` once; see the README)"
  [ "${KERNEL_UI:-egui}" != web ] || build_web
  # Voice is optional: with its speech models here, its program is built too, and a failure does not stop the start.
  if [ "$profile" != core ] && [ "${KERNEL_UI:-egui}" = web ] && [ -d "$repo/voice/models" ]; then
    "$repo/voice/build.sh" || echo "kernel: WARNING: the voice program did not build; voice is unavailable (voice/build.sh shows why)." >&2
  fi
fi
# A test run takes nothing of the person's: not their Gmail client file, not their keyring. Decided before the clearing.
isolated=0; { [ "${DOCKET_ISOLATED:-}" = 1 ] || [ -n "${KERNEL_APPROVAL_TEST:-}" ]; } && isolated=1
search_first="${KERNEL_SEARCH_FIRST:-${DOCKET_SEARCH_FIRST:-}}"
unverified_calc="${KERNEL_UNVERIFIED_CALC:-${DOCKET_UNVERIFIED_CALC:-}}"
for v in $(env | grep -o '^DOCKET_[A-Z0-9_]*'); do unset "$v"; done
exports="$("$cli" env "$SETTINGS")" || die "could not read $SETTINGS"
eval "$exports"
export DOCKET_DATA_DIR="$data" DOCKET_SOCKET="$sock" DOCKET_NO_HISTORY=1 DOCKET_EMBED_TOKENIZER=heuristic
# Both names carry the decided address, so that the saved file cannot send the service anywhere else.
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 OLLAMA_HOST="$model_url" DOCKET_INFERENCE_HOST="$model_url" DOCKET_CONFIG_FILE="$config_file"
[ -n "$reasoning" ] && export DOCKET_REASONING="$reasoning"
[ -n "$provider_kind" ] && export DOCKET_INFERENCE_PROVIDER="$provider_kind"
# The planner and memory search follow a model server on this machine. KERNEL_MODEL_ADDR (evaluation gate, --qwen4) decides
# the planner's address alone: memory search never goes through the gate. KERNEL_MODEL is another local model to plan with.
if [ -n "${KERNEL_MODEL_ADDR:-}" ]; then export DOCKET_KERNEL_MODEL_ADDR="$KERNEL_MODEL_ADDR"
elif [ -n "$model_addr" ]; then export DOCKET_KERNEL_MODEL_ADDR="$model_addr" DOCKET_KERNEL_EMBED_ADDR="$model_addr"; fi
[ -n "$gen_model" ] && export DOCKET_GEN_MODEL="$gen_model" DOCKET_KERNEL_MODEL="$gen_model"
[ -n "$embed_model" ] && export DOCKET_EMBED_MODEL="$embed_model"
[ -n "$planner_model" ] && export DOCKET_KERNEL_MODEL="$planner_model"
[ -n "$pdfium" ] && export DOCKET_PDFIUM_LIB="$pdfium"
[ -n "$auth_env" ] && export DOCKET_INFERENCE_AUTH_ENV="$auth_env"
[ -n "$auth_file" ] && export DOCKET_INFERENCE_AUTH_FILE="$auth_file"
# Who does table arithmetic: python (the settings file's default), shadow or rust (agent/intelligence/core/README.md).
[ -n "${KERNEL_RUST_EXECUTION:-}" ] && export DOCKET_RUST_EXECUTION="$KERNEL_RUST_EXECUTION"
# Who answers document questions: rust (default), in the service itself, or python (the worker). With rust the Python worker
# is started only when something needs it (on_demand). A remote model server is used only with its own opt-in (and HTTPS unless the second one is given).
export DOCKET_QUERY_EXECUTION="${KERNEL_QUERY_EXECUTION:-rust}"
[ -z "$search_first" ] || export DOCKET_SEARCH_FIRST="$search_first"
[ -z "$unverified_calc" ] || export DOCKET_UNVERIFIED_CALC="$unverified_calc"
if [ "$DOCKET_QUERY_EXECUTION" = rust ]; then export DOCKET_WORKER_LIFECYCLE="${KERNEL_WORKER_LIFECYCLE:-on_demand}"
elif [ -n "${KERNEL_WORKER_LIFECYCLE:-}" ]; then export DOCKET_WORKER_LIFECYCLE="$KERNEL_WORKER_LIFECYCLE"; fi
# Always stated, so that what was decided here is what runs (the saved file is read again by the service).
export DOCKET_ALLOW_REMOTE_INFERENCE="${allow_remote:-false}" DOCKET_ALLOW_INSECURE_REMOTE_INFERENCE="${allow_insecure:-false}" DOCKET_ALLOW_REMOTE_PLANNER="${allow_planner:-false}"
# One generation counter for the document worker and the kernel's planner; --cap stops both.
genlog="$(realpath -m "${genlog:-$st/generations.jsonl}")"; echo "$genlog" > "$st/genlog"
export PYTHONPATH="$repo/agent/python/src:$repo/scripts/alpha" ALPHA_GEN_LOG="$genlog"
[ -n "$cap" ] && export ALPHA_GEN_CAP="$cap"
export DOCKET_WORKER_CMD="$PY $repo/scripts/alpha/worker.py" DOCKET_IMPORT_CMD="$PY -m docket import-run"
# Live questions, only when the person turns lookups on (Settings, or DOCKET_LOOKUP=on). The service does them itself.
export DOCKET_LOOKUP_SEARXNG="${DOCKET_LOOKUP_SEARXNG:-http://127.0.0.1:8888}"
export DOCKET_LOOKUP_SEARXNG_START="$repo/voice/kivon/searxng.sh"
export DOCKET_LOOKUP_AUDIT="$repo/voice/data/kivon/outbound.jsonl"
[ -d "$repo/voice/models/geonames" ] && export DOCKET_LOOKUP_GEONAMES="$repo/voice/models/geonames"
[ -n "${KERNEL_LOOKUP:-}" ] && export DOCKET_LOOKUP="$KERNEL_LOOKUP"
# Obscura, when it has been built here: the lookup helper uses it for pages that only have text after their scripts run.
for o in "${KERNEL_OBSCURA:-}" "$repo"/../Artifacts/packages/obscura/*-docket*/obscura "$repo"/../Artifacts/packages/obscura/*/obscura; do
  [ -n "$o" ] && [ -x "$o" ] && { export DOCKET_KERNEL_PAGEREAD_OBSCURA="$(realpath "$o")"; break; }
done
# --pages: typed web addresses are read in the sandbox (they also need --cognition).
if [ "$pages" = 1 ]; then
  [ "$profile" != core ] || die "page reading is disabled by DOCKET_PROFILE=core"
  [ -n "${DOCKET_KERNEL_PAGEREAD_OBSCURA:-}" ] || die "no Obscura binary found (set KERNEL_OBSCURA)"
  export DOCKET_KERNEL_PAGEREAD=on
fi
export DOCKET_KERNEL=on DOCKET_KERNEL_DIR="$st/records" DOCKET_KERNEL_INTERPRET=on
# Saved memory is also matched by meaning, with the embedding model the document library uses; never through the gate.
[ "${KERNEL_SEMANTIC:-on}" = on ] && export DOCKET_KERNEL_EMBED="${embed_model:-$DOCKET_DEFAULT_EMBED_MODEL}"
# Records that were once sealed are only ever opened sealed.
if [ "$encrypt" = 1 ] || [ -f "$st/records/vault.check" ]; then
  existing=""; [ -f "$st/records/vault.check" ] && existing=" --existing"   # sealed records never get a new key
  export DOCKET_KERNEL_KEY_CMD="${KERNEL_KEY_CMD:-/usr/bin/python3 $repo/scripts/keyring_key.py$existing}"
fi
# Without --gmail-client, the person's own client file is used when there is one. Not in the core profile.
if [ -z "$gmail" ] && [ "$profile" != core ] && [ "$isolated" = 0 ]; then
  own="${XDG_CONFIG_HOME:-$HOME/.config}/docket/gmail-client.json"
  [ ! -f "$own" ] || gmail="$own"
fi
if [ -n "$gmail" ]; then
  [ -f "$gmail" ] || die "Gmail client file not found: $gmail"
  case "$gmail" in "$repo"/*|"$data"/*) die "keep the Gmail client file outside the repository and the data folder" ;; esac
  export DOCKET_GMAIL_CLIENT="$gmail"; [ -n "$gaccount" ] && export DOCKET_GMAIL_ACCOUNT="$gaccount"
  # The sign-in is kept in the desktop keyring. KERNEL_GMAIL_KEYRING_CMD names a stand-in for tests.
  keep="${KERNEL_GMAIL_KEYRING_CMD:-}"
  [ -n "$keep" ] || [ "$isolated" = 1 ] || keep="/usr/bin/python3 $repo/scripts/keyring_key.py --gmail"
  [ -z "$keep" ] || export DOCKET_GMAIL_KEYRING_CMD="$keep"
fi
if [ "$mail" = 1 ]; then
  export DOCKET_KERNEL_MAILBOX="${KERNEL_MAILBOX:-$repo/tests/fixtures/mail/mailbox.json}"
  browser="${KERNEL_BROWSER:-/usr/bin/google-chrome}"; [ -x "$browser" ] && export DOCKET_KERNEL_BROWSER="$browser"
fi
if [ "$acts" = 1 ]; then
  export DOCKET_KERNEL_ACTIONS=on
  if [ -n "${KERNEL_APPROVAL_TEST:-}" ]; then
    # the service accepts socket approval only in an isolated run, which refuses default and installed paths
    export DOCKET_KERNEL_APPROVAL=http-test DOCKET_ISOLATED=1
    echo "kernel: TEST MODE - any local process can approve actions. Fixtures only." >&2
  else
    # Only the window the service itself starts can approve; it inherits this environment.
    export DOCKET_KERNEL_APPROVER="$(app_bin)"
    export DOCKET_KERNEL_CLIENT=1 DOCKET_ALPHA_BANNER="Experimental agent kernel (test data only)" DOCKET_DEFAULT_VOICE="supertonic F1"
    export DOCKET_VOICE_LOG="$st/voice.jsonl" DOCKET_VOICE_CONTROL="$st/voice.cmd" DOCKET_VOICE_LAUNCH="$here/kernel.sh" DOCKET_ALPHA_DATA="$data"
  fi
  [ -n "${KERNEL_APPROVAL_TTL_S:-}" ] && export DOCKET_KERNEL_APPROVAL_TTL_S="$KERNEL_APPROVAL_TTL_S"
fi
# The web window cannot agree to anything by typing, so it needs its confirmation even when actions are off.
[ "$acts" = 1 ] || [ "${KERNEL_UI:-egui}" != web ] || export DOCKET_KERNEL_CONSENT_WINDOW="$(app_bin)"
[ "$cog" = 1 ] && export DOCKET_KERNEL_COGNITION=on
[ "$wsp" = 1 ] && export DOCKET_KERNEL_WORKSPACE="$data/workspace" DOCKET_KERNEL_TESTAPPS="$repo/tests/testapps/workspace-apps"
[ "$desk" = 0 ] || [ "$web" = 1 ] || die "--desk needs --web"
if [ "$web" = 1 ]; then
  [ -x "$repo/browser/.venv/bin/python" ] || die "browser environment missing: see browser/README.md"
  export DOCKET_KERNEL_WEB="$repo/browser/sandbox.sh" DOCKET_KERNEL_WEB_SITE="$site"
  [ "$show" = 1 ] && export DOCKET_KERNEL_WEB_HEADED=1
  case "$vision" in
    "") ;;
    ocr|image) export DOCKET_KERNEL_VISION="$vision" DOCKET_KERNEL_OCR="$repo/computer-control/visual/ocr.sh" ;;
    *) die "--vision must be ocr or image" ;;
  esac
  if [ "$desk" = 1 ]; then
    [ -n "$vision" ] && [ "$wsp" = 1 ] || die "--desk needs --vision and --workspace"
    [ -x "$repo/computer-control/visual/vendor/usr/bin/Xvfb" ] || die "Xvfb missing: it is expected in computer-control/visual/vendor/usr/bin"
    export DOCKET_KERNEL_DESK="$repo/computer-control/visual/desk.sh"
  fi
  [ "${KERNEL_WEB_SHOTS:-0}" = 1 ] && export DOCKET_KERNEL_WEB_SHOTS=1
fi
# The window may ask to be restarted by writing this file; ./docket start acts on it.
export DOCKET_RESTART_MARK="$st/restart"; rm -f "$DOCKET_RESTART_MARK"
rm -f "$sock"
rotate "$st/docketd.log"
setsid "$target/release/docketd" > "$st/docketd.log" 2>&1 & echo $! > "$st/docketd.pid"
for _ in $(seq 150); do [ -S "$sock" ] && break; alive || { tail -5 "$st/docketd.log" >&2; die "docketd exited"; }; sleep 0.2; done
[ -S "$sock" ] || die "docketd did not create its socket"
# The socket exists before the kernel has opened its records: wait for an answer, and pass on why if there is none.
for _ in $(seq 150); do
  curl -fsS -m 3 --unix-socket "$sock" http://localhost/v1/kernel/about >/dev/null 2>&1 && break
  alive || { grep -v '^.\[' "$st/docketd.log" | tail -3 >&2; die "docketd exited"; }; sleep 0.2
done
curl -fsS -m 3 --unix-socket "$sock" http://localhost/v1/kernel/about >/dev/null 2>&1 || die "the service did not become ready (see $st/docketd.log)"
if [ "$sample" = 1 ]; then
  folders=("$repo/scripts/alpha/sample-docs"); [ "$mail" = 1 ] && folders+=("$repo/tests/fixtures/project-docs")
  [ "$web" = 1 ] && folders+=("$repo/browser/docs")
  client import "${folders[@]}" || die "sample import failed (see $st/docketd.log)"
fi
echo "kernel: running. library $data. next: scripts/launch/kernel.sh chat --data $data" >&2
