#!/usr/bin/env bash
cd "$(dirname "$0")/.."; export HF_HUB_OFFLINE=1 HF_HOME=$PWD/models/hf
.venv-qwen/bin/python -I bench/tts_worker.py qwen 0.6B Ryan --repeats 1 --cancel --out samples/raw/qwen_0.6B_Ryan > results/tts_ind_qwen_0.6B_Ryan.jsonl 2> results/tts_ind_qwen.err
echo QWENDONE > build/qwen.done
