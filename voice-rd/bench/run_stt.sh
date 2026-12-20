#!/usr/bin/env bash
# Reproduce: bash bench/run_stt.sh [manifest]   (CPU only, offline)
cd "$(dirname "$0")/.."; M=${1:-bench/manifests/synth.jsonl}; N=$(basename $M .jsonl); mkdir -p results
W=models/whisper; Z=models/sherpa
for sys in "whisper:$W/ggml-base.en.bin" "whisper:$W/ggml-small.en.bin" "whisper:$W/ggml-small.bin" "whisper:$W/ggml-large-v3-turbo.bin" \
           "zip:$Z/zip-2023-06-26" "zip:$Z/zip-20M" "hybrid:$Z/zip-2023-06-26:$W/ggml-small.en.bin"; do
  t=$(echo "$sys" | tr '/:' '__'); .venv/bin/python -I bench/stt_worker.py "$sys" $M --out results/stt_${N}_$t.jsonl 2>/dev/null || echo "FAIL $sys"
done
.venv/bin/python -I bench/stt_score.py results/stt_${N}_*.jsonl
