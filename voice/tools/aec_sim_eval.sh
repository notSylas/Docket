#!/usr/bin/env bash
# Simulated echo + double-talk evaluation over FILES (no microphone, no loudspeaker). For each condition the assistant's recorded
# voice is delayed/attenuated into a "microphone" signal, a recorded question starts 3 s in, speex AEC processes it, and Whisper
# transcribes the user's part of the raw mix and of the cleaned output. Needs a free port for a private whisper-server.
set -euo pipefail
vr="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"; B="${VOICE_RD_BIN:-$vr/runtime/target/release/docket-voice-rd}"; P=${PORT:-38999}
O="$(mktemp -d)"; trap 'kill $W 2>/dev/null || true; rm -rf "$O"' EXIT
"$vr/build/whisper.cpp/build/bin/whisper-server" -m "$vr/models/whisper/ggml-small.en.bin" -t 8 --host 127.0.0.1 --port "$P" >/dev/null 2>&1 & W=$!; sleep 6
tr(){ curl -s -m 60 127.0.0.1:$P/inference -F file=@"$1" -F response_format=json -F temperature=0 | python3 -c "import json,sys;print(json.load(sys.stdin).get('text','').strip().replace('\n',' '))"; }
cut(){ python3 - "$1" "$2" <<'PY'
import wave,sys
w=wave.open(sys.argv[1]);d=w.readframes(w.getnframes());o=wave.open(sys.argv[2],'wb');o.setnchannels(1);o.setsampwidth(2);o.setframerate(16000)
o.writeframes(d[2*16000*2:2*16000*8])
PY
}
FAR="$vr/samples/conversation_raw/pocket-george/s3_financial.wav"; NEAR="${NEAR:-$vr/samples/questions/long_george.wav}"
echo "user clip alone: $(tr "$NEAR")"
for cond in "40 0.8" "120 0.4" "200 0.8" "80 1.2"; do read -r dl g <<<"$cond"
  "$B" aec-sim --far "$FAR" --near "$NEAR" --aec speex --delay-ms "$dl" --echo-gain "$g" --near-start 3 --out "$O" >"$O/m.json"
  cut "$O/mix.wav" "$O/a.wav"; cut "$O/cleaned_speex.wav" "$O/b.wav"
  echo "delay ${dl}ms echo-gain $g | no canceller: $(tr "$O/a.wav" | head -c 90) | speex: $(tr "$O/b.wav" | head -c 110)"
done
