#!/usr/bin/env bash
# Each run: qwen3:14b generating via local Ollama (GPU) while the speech workload runs on CPU. Reproduce: bash bench/run_concurrent.sh
cd "$(dirname "$0")/.."; export HF_HUB_OFFLINE=1 HF_HOME=$PWD/models/hf; C=".venv/bin/python -I bench/concurrent.py"
$C --tag baseline --no-tts --seconds 60
$C --tag kokoro_q_af_heart -- .venv/bin/python -I bench/tts_worker.py kokoro model_quantized af_heart --repeats 2 --cancel
$C --tag kokoro_fp32_af_heart -- .venv/bin/python -I bench/tts_worker.py kokoro model af_heart --repeats 2 --cancel
$C --tag pocketpy_18m -- .venv-pocket/bin/python -I bench/tts_worker.py pocket_py english_18m_2026-10 marius --repeats 3 --cancel
$C --tag pocketpy_default -- .venv-pocket/bin/python -I bench/tts_worker.py pocket_py english_2026-10 marius --repeats 3 --cancel
$C --tag pocketpy_2m -- .venv-pocket/bin/python -I bench/tts_worker.py pocket_py english_2m_2026-10 marius --repeats 3 --cancel
$C --tag rust_18m -- .venv/bin/python -I bench/tts_rust.py english_18m_2026-10 marius --repeats 3
$C --tag rust_default -- .venv/bin/python -I bench/tts_rust.py english_2026-10 marius --repeats 3
$C --tag whisper_small_en -- .venv/bin/python -I bench/whisper_server_latency.py models/whisper/ggml-small.en.bin bench/manifests/synth.jsonl
$C --tag qwen_subset -- .venv-qwen/bin/python -I bench/tts_worker.py qwen 0.6B Ryan --repeats 1 --only conv1,unc1
echo CONDONE > build/con.done
