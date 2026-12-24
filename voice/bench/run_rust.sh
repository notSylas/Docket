#!/usr/bin/env bash
cd "$(dirname "$0")/.."; export HF_HUB_OFFLINE=1 HF_HOME=$PWD/models/hf
rm -f results/tts_rust_*; for m in english_2026-10 english_18m_2026-10 english_7m_2026-10 english_2m_2026-10; do
  .venv/bin/python -I bench/tts_rust.py $m marius --repeats 4 --out samples/raw/rust_${m}_marius > results/tts_rust_${m}_marius.jsonl 2>results/tts_rust_${m}.err; done
