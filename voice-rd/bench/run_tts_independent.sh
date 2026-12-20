#!/usr/bin/env bash
# Reproduce: bash bench/run_tts_independent.sh   (offline; models must already be cached)
set -u; cd "$(dirname "$0")/.."; export HF_HUB_OFFLINE=1 HF_HOME=$PWD/models/hf; R=${REPEATS:-5}
mkdir -p results samples/raw
run(){ # name venv engine variant voice
  echo ">> $1"; $2/bin/python -I bench/tts_worker.py $3 $4 $5 --repeats $R --cancel --out samples/raw/$1 > results/tts_ind_$1.jsonl 2> results/tts_ind_$1.err; }
for v in af_heart am_michael; do for m in model model_quantized; do run kokoro_${m}_$v .venv kokoro $m $v; done; done
for m in english_2026-10 english_18m_2026-10 english_7m_2026-10 english_2m_2026-10; do for v in marius; do run pocketpy_${m}_$v .venv-pocket pocket_py $m $v; done; done
