#!/usr/bin/env bash
cd "$(dirname "$0")/.."; export HF_HUB_OFFLINE=1 HF_HOME=$PWD/models/hf
sleep 1
for m in english_2026-10 english_18m_2026-10 english_7m_2026-10 english_2m_2026-10; do
  echo ">> rust $m"; .venv/bin/python -I bench/tts_rust.py $m marius --repeats 4 --out samples/raw/rust_${m}_marius > results/tts_rust_${m}_marius.jsonl 2>results/tts_rust_${m}.err; done
echo ">> qwen"; REPEATS=2 .venv-qwen/bin/python -I bench/tts_worker.py qwen 0.6B Ryan --repeats 2 --cancel --out samples/raw/qwen_0.6B_Ryan > results/tts_ind_qwen_0.6B_Ryan.jsonl 2> results/tts_ind_qwen.err
echo ALLDONE
