#!/usr/bin/env bash
# Verifies inference with NO network: runs each runtime inside an empty network namespace (unshare -rn) with HF offline.
# Setup (downloads) is the only step that needs network. Usage: bash tools/offline_check.sh
cd "$(dirname "$0")/.."; export HF_HUB_OFFLINE=1 HF_HOME=$PWD/models/hf TRANSFORMERS_OFFLINE=1
NS="unshare -rn"
echo "namespace has no route:"; $NS bash -c 'ip -brief addr 2>/dev/null | head -3; curl -s -m 3 -o /dev/null -w "curl rc=%{exitcode}\n" https://huggingface.co || true'
echo "== whisper.cpp";  $NS bin/whisper-cli -m models/whisper/ggml-small.en.bin -f samples/jfk.wav -nt -np 2>/dev/null | head -2
echo "== sherpa zipformer"; $NS .venv/bin/python -I bench/stt_worker.py zip:models/sherpa/zip-2023-06-26 bench/manifests/smoke.jsonl --out /dev/stdout 2>&1 | cut -c1-200 | head -2
echo "== kokoro";       $NS .venv/bin/python -I bench/tts_worker.py kokoro model_quantized af_heart --repeats 0 --only conv1 2>&1 | cut -c1-160 | head -3
echo "== pocket python"; $NS .venv-pocket/bin/python -I bench/tts_worker.py pocket_py english_2m_2026-10 marius --repeats 0 --only conv1 2>&1 | cut -c1-160 | head -3
echo "== pocket rust";  $NS bin/pocket-rust/*/pocket-tts generate --language english_2m_2026-10 --voice marius --text "Offline check." --output-path /tmp/claude-1000/s/325070195211/scratchpad/off.wav 2>&1 | tail -3 | cut -c1-160
echo "== qwen3-tts";    $NS .venv-qwen/bin/python -I bench/tts_worker.py qwen 0.6B Ryan --repeats 0 --only conv1 2>&1 | cut -c1-160 | head -3
