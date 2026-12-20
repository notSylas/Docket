#!/usr/bin/env bash
cd "$(dirname "$0")/.."; export HF_HUB_OFFLINE=1 HF_HOME=$PWD/models/hf
run(){ # tag py engine variant voice
  $2 -I bench/underrun_sim.py $3 $4 $5; }
for cfg in "kokoro model_quantized af_heart .venv/bin/python" "pocket_py english_2026-10 marius .venv-pocket/bin/python" "pocket_py english_18m_2026-10 marius .venv-pocket/bin/python" "pocket_py english_2m_2026-10 marius .venv-pocket/bin/python"; do
  set -- $cfg; run idle $4 $1 $2 $3 > results/underrun_idle_$1_$2.jsonl 2>/dev/null
  .venv/bin/python -I bench/concurrent.py --tag ur_$1_$2 -- $4 -I bench/underrun_sim.py $1 $2 $3 >/dev/null 2>&1; mv results/tts_con_ur_$1_$2.jsonl results/underrun_con_$1_$2.jsonl
done
echo done > build/ur.done
