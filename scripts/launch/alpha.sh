#!/usr/bin/env bash
# LEGACY, kept for reference: use ./docket (its `voice` command is expected to fail). Docket Private Alpha 01: one launcher for the desktop app, docketd, the Python worker and the KIVON gateway/voice companion.
# Experimental (Candidate C settings). Supervised private-alpha use only; not for consequential decisions.
#   scripts/launch/alpha.sh start  [--data DIR] [--mode private|connected|hybrid] [--no-app] [--sample]   (--sample imports scripts/alpha/sample-docs into an empty library)
#   scripts/launch/alpha.sh check                                 (preflight: models, engines, Ollama, GPU memory; runs nothing heavy)
#   (start keeps the local model loaded for 20 minutes at a time so the first question is not a cold load; --no-warm turns that off)
#   scripts/launch/alpha.sh voice  [--mic ID] [--no-wake] [--proactivity off|low|balanced|high] [--rate 0.8..1.4] [--barge-in]        (second terminal; attaches to the running alpha, never starts a daemon)
#   scripts/launch/alpha.sh voices [list|preview NAME|use NAME]   (choose and hear the spoken voice; no model runs)
#   scripts/launch/alpha.sh prefs [show|clear]                    (inspect or reset saved preferences)
#   scripts/launch/alpha.sh diag                                  (latencies, levels, wake results and confirmation reasons from the last voice session)
#   scripts/launch/alpha.sh mic    [--mic ID]                    (microphone check: 3 s of silence, then 6 s of you talking; changes nothing)
#   scripts/launch/alpha.sh type   "question" ...                (typed through the same KIVON gateway)
#   scripts/launch/alpha.sh status | stop | gens
set -uo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; repo="$(cd "$here/../.." && pwd)"; vr="$repo/voice"
SETTINGS="$repo/config/kernel-settings.json"
PY="${DOCKET_WORKER_PYTHON:-$repo/agent/python/.venv-worker/bin/python}"          # has the audited semantic-experiment extras (Pint, Recognizers)
REAL_LIB="${XDG_DATA_HOME:-$HOME/.local/share}/docket"
die() { echo "alpha: $*" >&2; exit 1; }
cmd="${1:-help}"; shift || true
echo "note: scripts/launch/alpha.sh is a legacy launcher; use ./docket (./docket help)." >&2
tts=""; vname=""; rest=(); data="${ALPHA_DATA:-$HOME/docket-alpha-scratch}"; mode=private; app=1; sample=0; mic=""; wake=on; proactivity=low; barge=0; warm=20; rate=""
while [ $# -gt 0 ]; do case "$1" in
  --data) data="$2"; shift 2 ;; --mode) mode="$2"; shift 2 ;; --no-app) app=0; shift ;; --sample) sample=1; shift ;;
  --mic) mic="$2"; shift 2 ;; --tts) tts="$2"; shift 2 ;; --voice) vname="$2"; shift 2 ;; --no-wake) wake=off; shift ;; --proactivity) proactivity="$2"; shift 2 ;; --barge-in) barge=1; shift ;; --rate) rate="$2"; shift 2 ;; --no-warm) warm=; shift ;; *) rest+=("$1"); shift ;; esac; done
cfg() { "$vr/.venv-kivon/bin/python" -c "import tomllib,sys;c=tomllib.load(open('$vr/kivon/kivon.toml','rb'));print(c[sys.argv[1]][sys.argv[2]])" "$1" "$2"; }
case "$mode" in private|connected|hybrid) ;; *) die "--mode must be private, connected or hybrid" ;; esac
data="$(realpath -m "$data")"; st="$data/.alpha"                     # sockets live under .alpha (short path)
sock="$st/d.sock"; gsock="$st/k.sock"
. "$repo/scripts/launch/inference.sh"
docket_load_config
gen_model="${DOCKET_GEN_MODEL:-$DOCKET_DEFAULT_GEN_MODEL}"; embed_model="${DOCKET_EMBED_MODEL:-$DOCKET_DEFAULT_EMBED_MODEL}"
guard() {
  case "$data/" in "$(realpath -m "$REAL_LIB")"/*) die "refusing: $data is the real Docket library." ;; esac
  [ "$data" = "$(realpath -m "$HOME")" ] && die "refusing: pick a dedicated scratch directory, not your home."
  if [ -e "$data" ] && [ -n "$(ls -A "$data" 2>/dev/null)" ] && [ ! -f "$data/.docket-private-alpha" ]; then
    die "refusing: $data is not empty and is not a private-alpha scratch library (no .docket-private-alpha marker)."; fi
}
docs() {   # indexed documents in the library this alpha is using ("?" when the daemon cannot say)
  curl -fsS -m 3 --unix-socket "$sock" http://x/v1/documents 2>/dev/null | "$PY" -c 'import json,sys;print(json.load(sys.stdin)["total"])' 2>/dev/null || echo "?"
}
alive() { [ -f "$st/$1.pid" ] && kill -0 "$(cat "$st/$1.pid")" 2>/dev/null; }
case "$cmd" in
help|-h|--help) sed -n 2,14p "$0"; exit 0 ;;
check)
  bad=0; ok() { echo "  ok       $1"; }; no() { echo "  MISSING  $1"; bad=1; }; warn() { echo "  note     $1"; }
  for f in "$vr/runtime/target/release/docket-voice-rd" "$vr/build/whisper.cpp/build/bin/whisper-server" "$vr/models/whisper/ggml-small.en.bin" \
           "$vr/models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8/encoder.int8.onnx" "$vr/.venv-pocket/bin/python" "$vr/.venv-kivon/bin/python" "$PY"; do
    [ -e "$f" ] && ok "${f#$repo/}" || no "${f#$repo/}"; done
  for f in "$vr/build/whisper.cpp/build-hip/bin/whisper-server" "$vr/models/whisper/ggml-large-v3-turbo-q5_0.bin"; do
    [ -e "$f" ] && ok "${f#$repo/}" || warn "${f#$repo/} is absent: recognition falls back to the CPU (voice-rd/setup-rc.sh build)"; done
  curl -fsS -m 3 http://127.0.0.1:11434/api/tags >/dev/null 2>&1 && ok "Ollama answers on 127.0.0.1:11434" || no "Ollama (start it: ollama serve)"
  models="$(ollama list 2>/dev/null)"   # captured first: with pipefail, grep -q closing the pipe early reads as a failure
  for m in "$gen_model" "$embed_model"; do
    case "$m" in *:*) full="$m" ;; *) full="$m:latest" ;; esac
    awk -v m="$full" '$1 == m {f=1} END {exit !f}' <<<"$models" && ok "model $m" || no "model $m"; done
  exit $bad ;;
status)
  [ -d "$st" ] || die "no alpha at $data (start it with: scripts/launch/alpha.sh start --data $data)"
  for s in docketd gateway; do alive $s && echo "$s: running (pid $(cat "$st/$s.pid"))" || echo "$s: stopped"; done
  echo "data: $data  mode: $(cat "$st/mode" 2>/dev/null)  indexed documents: $(docs)"; echo "generations used: $(cat "$st/generations.jsonl" 2>/dev/null | wc -l)"; exit 0 ;;
diag)   # what the voice companion did, from its own log (no audio is kept or read)
  [ -s "$st/voice.jsonl" ] || die "no voice log yet: run  scripts/launch/alpha.sh voice  and talk first"
  python3 "$vr/tools/voice_diag.py" "$st/voice.jsonl"
  echo; echo "microphone right now:  scripts/launch/alpha.sh mic      (silence, then speech, with a plain verdict)"; exit 0 ;;
gens) wc -l < "$st/generations.jsonl" 2>/dev/null || echo 0; exit 0 ;;
stop)
  for s in gateway docketd; do
    alive $s || continue
    kill "$(cat "$st/$s.pid")"
    for _ in $(seq 100); do alive $s || break; sleep 0.1; done      # return only once it has exited, so a restart works at once
    alive $s && echo "$s did not exit within 10 s (pid $(cat "$st/$s.pid"))" || echo "stopped $s"
  done
  [ -f "$st/searxng-started" ] && { "$vr/kivon/searxng.sh" stop >/dev/null 2>&1 || true; rm -f "$st/searxng-started"; }
  rm -f "$sock" "$gsock"; exit 0 ;;
type)
  alive gateway || die "alpha is not running"
  cd "$vr" && exec .venv-kivon/bin/python -m kivon.cli --socket "$gsock" "${rest[@]}" ;;
mic)
  bin="$vr/runtime/target/release/docket-voice-rd"; [ -x "$bin" ] || die "voice runtime not built"
  cd "$vr/runtime" && . ./env.sh
  run() { "$bin" mic --seconds "$1" ${mic:+--mic "$mic"} 2>/dev/null | sed -n '/^{/,$p'; }
  echo "Microphone: $(pactl get-default-source 2>/dev/null)${mic:+  (selected: $mic)}"
  echo "1/2  Stay SILENT for 3 seconds..."; quiet="$(run 3)"
  echo "2/2  Now say, at normal volume: 'Hey Kivon, what is the notice period in the supplier agreement?'  (6 seconds)"; loud="$(run 6)"
  QUIET="$quiet" LOUD="$loud" "$PY" - <<'PYE'
import json, os
q, l = (json.loads(os.environ[k]) for k in ("QUIET", "LOUD"))
qa, la = q["after_resample"], l["after_resample"]
print(f"\ndevice: {l['device_rate']} Hz, capture dropped {l['dropped']}, xruns {l['xruns']}")
print(f"silence: loudest {qa['loudest_dbfs']} dBFS, speech score {qa['best_speech_score']:.2f}, speech frames {q['speech_frames']}")
print(f"speech : loudest {la['loudest_dbfs']} dBFS, speech score {la['best_speech_score']:.2f}, speech frames {l['speech_frames']}, clipped {la['clipped_samples']}")
margin = la["loudest_dbfs"] - qa["loudest_dbfs"]
if l["speech_frames"] < 3:
    print("verdict: no speech was detected while you spoke. Check the right microphone is selected (scripts/launch/alpha.sh mic --mic <part of its name>), that it is not muted, and that you spoke during step 2.")
elif la["clipped_samples"] > 20:
    print("verdict: the speech is clipping. Lower the input volume in system sound settings (not changed here).")
elif la["loudest_dbfs"] < -45 or margin < 15:
    print(f"verdict: speech was detected but is quiet ({margin:.0f} dB above the room). Move closer or raise the input volume yourself (not changed here).")
else:
    print(f"verdict: good. Speech peaks {margin:.0f} dB above the room noise. The -50 to -60 dBFS readings seen while idle are the room, not your voice.")
PYE
  exit 0 ;;
voices)
  # Voice choices. Previews are pre-rendered sentences (no model is run); the choice is saved for the next `voice` start.
  vp="$st/voice.pref"; samples="$vr/samples/conversation_raw"; newer="$vr/samples/rc_preview"
  declare -A eng=([supertonic-F1]="supertonic F1" [supertonic-M1]="supertonic M1" [pocket-george]="pocket george" [kokoro-af_heart]="kokoro af_heart" [kitten-mini-Eleanor]="kitten-mini Eleanor" [kitten-mini-Danny]="kitten-mini Danny")
  declare -A info=([supertonic-F1]="Supertonic 3 - about 0.5 GB RAM, real-time factor 0.09, first audio 0.36 s, speaking rate"
                   [supertonic-M1]="Supertonic 3 - about 0.5 GB RAM, real-time factor 0.09, first audio 0.34 s, speaking rate"
                   [pocket-george]="Pocket TTS - about 1.0 GB RAM, real-time factor 0.18-0.20, first sentence 0.55 s (default, streams)"
                   [kokoro-af_heart]="Kokoro - about 0.95 GB RAM, real-time factor 0.12-0.22, first sentence 0.60 s"
                   [kitten-mini-Eleanor]="Kitten mini - about 1.06 GB RAM, real-time factor 0.11-0.26, first sentence 0.48 s"
                   [kitten-mini-Danny]="Kitten mini - about 1.08 GB RAM, real-time factor 0.14-0.28, first sentence 0.96 s")
  sub="${rest[0]:-list}"
  case "$sub" in
  list) echo "current: $(cat "$vp" 2>/dev/null || echo 'pocket george (default)')"; echo
        for k in "${!eng[@]}"; do printf '  %-22s %s\n' "${eng[$k]}" "${info[$k]}"; done | sort
        echo; echo "preview:  scripts/launch/alpha.sh voices preview <supertonic-F1|supertonic-M1|pocket-george|kokoro-af_heart|kitten-mini-Eleanor|kitten-mini-Danny>"
        echo "choose:   scripts/launch/alpha.sh voices use <name>     (takes effect the next time you run: scripts/launch/alpha.sh voice)"
        echo "or one run only:  scripts/launch/alpha.sh voice --tts kokoro --voice af_heart"; exit 0 ;;
  preview) k="${rest[1]:-}"; [ -n "${eng[$k]:-}" ] || die "unknown voice '$k' (scripts/launch/alpha.sh voices)"
        f="$(ls "$newer/$k"/*.wav 2>/dev/null | sed -n '1p;4p;9p')"; [ -n "$f" ] || f="$(ls "$samples/$k"/*.wav 2>/dev/null | head -3)"; [ -n "$f" ] || die "no preview audio for $k"
        for w in $f; do echo "playing $(basename "$w")"; (command -v paplay >/dev/null && paplay "$w") || aplay -q "$w"; done; exit 0 ;;
  use) k="${rest[1]:-}"; [ -n "${eng[$k]:-}" ] || die "unknown voice '$k' (scripts/launch/alpha.sh voices)"
        mkdir -p "$st"; echo "${eng[$k]}" > "$vp"; echo "saved: ${eng[$k]} (restart the voice companion to hear it)"; exit 0 ;;
  *) die "voices [list|preview NAME|use NAME]" ;; esac ;;
prefs)
  # Durable preferences the alpha keeps (only what you chose explicitly). Working conversation context is separate and lives in conversations/.
  sub="${rest[0]:-show}"
  case "$sub" in
  show) echo "voice:           $(cat "$st/voice.pref" 2>/dev/null || echo '(default)')"
        echo "stored chats:    $(ls "$st/conversations" 2>/dev/null | wc -l) (text and citation references only; no audio)"
        echo "clear with:      scripts/launch/alpha.sh prefs clear     (resets the voice choice; conversations are deleted from the desktop menu)"; exit 0 ;;
  clear) rm -f "$st/voice.pref"; echo "voice choice cleared"; exit 0 ;;
  *) die "prefs [show|clear]" ;; esac ;;
voice)
  alive docketd && alive gateway || die "alpha is not running; start it first (scripts/launch/alpha.sh start)."
  bin="$vr/runtime/target/release/docket-voice-rd"; [ -x "$bin" ] || die "voice runtime not built: (cd voice-rd/runtime && . ./env.sh && cargo build --release)"
  names="$("$vr/.venv-kivon/bin/python" -c "import tomllib;print(','.join(tomllib.load(open('$vr/kivon/kivon.toml','rb'))['identity']['wake_names']))")"
  : > "$st/voice.jsonl"
  n="$(docs)"; echo "alpha: library $data  |  indexed documents: $n  |  desktop and voice share this daemon" >&2
  [ "$n" = "0" ] && echo "alpha: the library is empty. Import documents in the desktop app first (Import, then scripts/alpha/sample-docs/); until then KIVON will say so." >&2
  cd "$vr/runtime" && . ./env.sh
  case "$proactivity" in off|low|balanced|high) ;; *) die "--proactivity must be off, low, balanced or high" ;; esac
  : > "$st/voice.cmd"
  [ -f "$st/voice.default" ] && read -r d_engine d_voice < "$st/voice.default"
  pref=(); [ -f "$st/voice.pref" ] && read -r -a pref < "$st/voice.pref"       # the voice chosen with: scripts/launch/alpha.sh voices use NAME
  echo "alpha: voice ${tts:-${pref[0]:-default}} ${vname:-${pref[1]:-}}" >&2
  # Barge-in (interrupting KIVON while it is speaking) needs echo cancellation and is experimental: untested with a person on real speakers.
  bargeopts=(); [ "$barge" = 1 ] && { bargeopts=(--barge-in --aec speex); echo "alpha: barge-in is experimental (speex echo cancellation); use headphones if it cuts itself off." >&2; }
  # this launcher passes the gateway socket, which only the docket answerer speaks to
  exec "$bin" talk --answerer docket --log "$st/voice.jsonl" --control "$st/voice.cmd" --partials on --proactivity "$proactivity" "${bargeopts[@]}" --socket "$gsock" --hands-free --assistant "$(cfg identity name)" \
     --tts "${tts:-${pref[0]:-${KIVON_ENGINE:-${d_engine:-$(cfg identity voice_engine)}}}}" --voice "${vname:-${pref[1]:-${KIVON_VOICE:-${d_voice:-$(cfg identity voice)}}}}" --wake "$wake" --wake-names "$names" ${rate:+--rate "$rate"} \
     --sleep-after "$(cfg conversation sleep_after_s)" ${mic:+--mic "$mic"} ;;
start) ;;
*) die "unknown command '$cmd' (try: scripts/launch/alpha.sh help)" ;;
esac

# ---------------- start ----------------
guard
mkdir -p "$data" "$st"; touch "$data/.docket-private-alpha"
for p in docketd gateway; do alive $p && die "alpha already running for $data (scripts/launch/alpha.sh stop --data $data)"; done
[ -x "$PY" ] || die "worker python missing: $PY"
[ -x "$repo/agent/python/.venv/bin/docket" ] || die "backend venv missing"
[ -x "$vr/.venv-kivon/bin/python" ] || die "KIVON venv missing: voice-rd/.venv-kivon"
curl -fsS -m 3 http://127.0.0.1:11434/api/tags >/dev/null 2>&1 || die "Ollama is not answering on 127.0.0.1:11434 (start it: ollama serve)"
full="$gen_model"; case "$full" in *:*) ;; *) full="$full:latest" ;; esac
awk -v m="$full" '$1 == m {f=1} END {exit !f}' <<<"$(ollama list 2>/dev/null)" || die "model $gen_model is not installed"
config_file="$(docket_config_file)"; reasoning="${DOCKET_REASONING:-}"
echo "building (offline, release)..." >&2
(cd "$repo" && cargo build --release --offline -q -p docketd -p docket-app) || die "cargo build failed"
# Environment: nothing inherited from DOCKET_*; Candidate C settings selected explicitly from the committed file.
for v in $(env | grep -o '^DOCKET_[A-Z0-9_]*'); do unset "$v"; done
eval "$("$PY" - "$SETTINGS" <<'PYE'
import json,sys,shlex
for k,v in json.load(open(sys.argv[1])).items():
    if v is None or k in ('data_dir','embed_tokenizer'): continue
    v=str(v).lower() if isinstance(v,bool) else (json.dumps(v) if isinstance(v,(list,dict)) else str(v))
    print(f"export DOCKET_{k.upper()}={shlex.quote(v)}")
PYE
)"
export DOCKET_DATA_DIR="$data" DOCKET_SOCKET="$sock" DOCKET_NO_HISTORY=1 DOCKET_EMBED_TOKENIZER=heuristic
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 OLLAMA_HOST=http://127.0.0.1:11434 DOCKET_INFERENCE_HOST=http://127.0.0.1:11434
export DOCKET_GEN_MODEL="$gen_model" DOCKET_EMBED_MODEL="$embed_model" DOCKET_CONFIG_FILE="${config_file:-/dev/null}"
[ -z "$reasoning" ] || export DOCKET_REASONING="$reasoning"
export PYTHONPATH="$repo/agent/python/src:$repo/scripts/alpha" ALPHA_GEN_LOG="$st/generations.jsonl"   # every Qwen call, worker and gateway; ALPHA_GEN_CAP=N stops at N
export DOCKET_WORKER_CMD="$PY $repo/scripts/alpha/worker.py"
export DOCKET_IMPORT_CMD="$PY -m docket import-run"   # the worker wrapper must not be reused for imports
echo "$mode" > "$st/mode"; rm -f "$sock" "$gsock"
setsid "$repo/target/release/docketd" > "$st/docketd.log" 2>&1 & echo $! > "$st/docketd.pid"
for _ in $(seq 150); do [ -S "$sock" ] && break; alive docketd || { tail -5 "$st/docketd.log" >&2; die "docketd exited"; }; sleep 0.2; done
[ -S "$sock" ] || die "docketd did not create its socket"
rm -f "$st/searxng-started"
if [ "$mode" != private ]; then   # connected/hybrid only: the local search container (your queries then leave the machine via it)
  if "$vr/kivon/searxng.sh" start >"$st/searxng.log" 2>&1; then touch "$st/searxng-started"; else echo "alpha: search service did not start; web answers will say so" >&2; fi
fi
mkdir -p "$vr/data/kivon"
(cd "$vr" && exec .venv-kivon/bin/python -m kivon.gateway --socket "$gsock" --docketd "$sock" --mode "$mode" --log "$st/routes.jsonl" --conversations "$st/conversations" --scrub-log "$st/voice.jsonl" ${warm:+--keep-warm "$warm"} \
   > "$st/gateway.log" 2>&1) & echo $! > "$st/gateway.pid"
for _ in $(seq 100); do [ -S "$gsock" ] && break; sleep 0.1; done
[ -S "$gsock" ] || die "KIVON gateway did not start (see $st/gateway.log)"
cleanup() {
  for s in gateway docketd; do [ -f "$st/$s.pid" ] && kill "$(cat "$st/$s.pid")" 2>/dev/null; done
  [ -f "$st/searxng-started" ] && { "$vr/kivon/searxng.sh" stop >/dev/null 2>&1 || true; rm -f "$st/searxng-started"; }
  rm -f "$sock" "$gsock"; }
trap cleanup EXIT
trap 'exit 0' INT TERM        # leave the script (the EXIT trap then cleans up); without this the wait loop carried on
# The short sample library, only into an empty scratch library and only when asked (--sample).
count="?"
if [ "$sample" = 1 ]; then   # the worker may still be starting: wait for a real count rather than skipping the import
  for _ in $(seq 120); do count="$(docs)"; [ "$count" != "?" ] && break; sleep 0.5; done
  [ "$count" = "?" ] && echo "alpha: the library did not answer in time; samples not imported (import scripts/alpha/sample-docs/ in the app)" >&2
fi
if [ "$count" = "0" ]; then
  echo "alpha: importing the sample documents..." >&2
  body="$("$PY" -c 'import json,pathlib,sys;print(json.dumps({"paths":sorted(str(p) for p in pathlib.Path(sys.argv[1]).iterdir() if p.is_file())}))' "$repo/scripts/alpha/sample-docs")"
  id="$(curl -fsS -m 30 --unix-socket "$sock" -H 'content-type: application/json' -d "$body" http://x/v1/imports | "$PY" -c 'import json,sys;print(json.load(sys.stdin)["import_id"])')" \
    || die "the sample import could not be started (see $st/docketd.log)"
  state=""
  for _ in $(seq 600); do
    state="$(curl -fsS -m 5 --unix-socket "$sock" "http://x/v1/imports/$id" | "$PY" -c 'import json,sys;print(json.load(sys.stdin)["state"])' 2>/dev/null)"
    case "$state" in succeeded|partial|failed|cancelled) break ;; esac; sleep 0.5
  done
  echo "alpha: sample import $state; indexed documents: $(docs)" >&2
fi
cat >&2 <<B
=== Docket Private Alpha 01 (experimental, Candidate C settings; not for consequential use) ===
 library (scratch): $data        mode: $mode
 daemon: $sock   KIVON gateway: $gsock   logs: $st/
 voice companion (other terminal):  scripts/launch/alpha.sh voice --data $data    (release candidate: scripts/launch/kivon-rc.sh voice)
B
export DOCKET_DEFAULT_VOICE="${KIVON_ENGINE:-$(cfg identity voice_engine)} ${KIVON_VOICE:-$(cfg identity voice)}"
echo "$DOCKET_DEFAULT_VOICE" > "$st/voice.default"   # a voice started from another terminal uses the same one
export DOCKETD_BIN="$repo/target/release/docketd" DOCKET_VOICE_LOG="$st/voice.jsonl" DOCKET_VOICE_CONTROL="$st/voice.cmd" DOCKET_VOICE_LAUNCH="$here/alpha.sh" DOCKET_ALPHA_DATA="$data" DOCKET_ALPHA_BANNER="${KIVON_BANNER:-Private alpha 01 - experimental} ($mode mode)"
# The desktop talks to the KIVON gateway (which relays everything else to docketd), so typed and spoken questions share one conversation.
if [ "$app" = 1 ]; then DOCKET_SOCKET="$gsock" "$repo/target/release/docket-app"; else echo "services running; Ctrl-C to stop" >&2; while alive docketd; do sleep 2; done; fi   # `alpha.sh stop` ends this too
