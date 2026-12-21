#!/usr/bin/env bash
# Record YOUR voice reading the control sentences, for the recognizer comparison. Recordings stay in
# samples/recordings/ (never committed, never sent anywhere). Usage: demo/record-set.sh [part of a microphone name]
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p samples/recordings
source_args=()
if [ $# -gt 0 ]; then
  name=$(pactl list short sources | awk '{print $2}' | grep -v monitor | grep -i -m1 "$1"); source_args=(--device="$name")
fi
i=0
while IFS= read -r line <&3; do
  i=$((i + 1)); f=$(printf 'samples/recordings/%02d.wav' "$i")
  printf '\n%d/25  Read aloud, naturally:\n\n    %s\n\n' "$i" "$line"
  while true; do
    read -rp "Enter to start recording (s = skip): " a; [ "$a" = s ] && break
    parecord "${source_args[@]}" --rate=16000 --channels=1 --file-format=wav "$f" & p=$!
    read -rp "Recording... Enter when done: "; kill $p; wait $p 2>/dev/null || true
    read -rp "Keep it? Enter = yes, r = again: " b; [ "$b" = r ] || break
  done
done 3< bench/stt_controls.txt
echo "Done. Now: .venv/bin/python -I bench/compare_stt.py recordings"
