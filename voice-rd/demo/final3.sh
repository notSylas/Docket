#!/usr/bin/env bash
# The three voices rated 5/5, speaking through the real playback path, so you hear what the assistant would sound like.
#   demo/final3.sh            all three, one after another
#   demo/final3.sh "text"     your own sentence
# Then try one in conversation:  demo/run.sh --hands-free --mic D07 --tts <engine> --voice <voice>
set -euo pipefail
cd "$(dirname "$0")/.."
text=${1:-"I found it. Actual Marigold Chai revenue in July two thousand twenty-five was four thousand seven hundred twenty-five thousand rupees. The board memo and the operations deck disagree on the next target, so please check both before you rely on it. The sources are on your screen."}
while read -r label engine voice; do
  echo "== $label:  --tts $engine --voice $voice"
  ./runtime/target/release/docket-voice-rd say "$text" --answerer ollama --stt-check off --tts "$engine" --voice "$voice" </dev/null 2>/dev/null
  sleep 1
done <<'LIST'
A pocket george
B kokoro af_heart
C kitten-mini Eleanor
LIST
