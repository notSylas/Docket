#!/bin/bash
# Replay a recorded request through the voice runtime against the stub kernel. No model, microphone or speaker.
#   research/m8-nexus/stt_live.sh WAV STT [repeats]     prints what was heard
repo="$(cd "$(dirname "$0")/../.." && pwd)"; V="$repo/voice-rd"; t="$(mktemp -d /tmp/m8stt.XXXXXX)"; trap 'kill $stub 2>/dev/null; rm -rf "$t"' EXIT
python3 "$V/tools/stub_kernel.py" "$t/s" "$t/stub.jsonl" & stub=$!
for _ in $(seq 50); do [ -S "$t/s" ] && break; sleep 0.1; done
cd "$V/runtime" && . ./env.sh
for _ in $(seq "${3:-1}"); do
  : > "$t/ev.jsonl"
  timeout 60 target/release/docket-voice-rd talk --answerer kernel --socket "$t/s" --log "$t/ev.jsonl" --hands-free --wake on --wake-names Kivon --assistant Kivon \
     --stt "$2" --tts supertonic --voice F1 --partials off --proactivity off --input-wav "$1" --echo-gain 0 --tail 8 >/dev/null 2>&1 </dev/null
  python3 -c 'import json,sys
for l in open(sys.argv[1]):
    e=json.loads(l)
    if e["event"]=="session_start": engine=e["data"]["stt"]
    if e["event"]=="transcript": print(engine, "|", e["data"]["raw_transcript"])' "$t/ev.jsonl"
done
