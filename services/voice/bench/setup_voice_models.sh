#!/usr/bin/env bash
# Evaluation-only downloads, pinned. Licences: Kitten mini Apache-2.0, Chatterbox MIT, Parakeet CC-BY-4.0, Smart Turn BSD-2.
set -euo pipefail
cd "$(dirname "$0")/.."
export HF_HOME="$PWD/models/hf" HF_HUB_DISABLE_PROGRESS_BARS=1
unset HF_HUB_OFFLINE
cpu=https://download.pytorch.org/whl/cpu

[ -d .venv-kitten ] || python3 -m venv .venv-kitten
.venv-kitten/bin/pip install -q --extra-index-url $cpu "torch==2.6.0+cpu" "transformers>=4.55,<5" onnxruntime numpy scipy soundfile safetensors huggingface_hub num2words spacy regex addict
.venv-kitten/bin/pip install -q --no-deps kittenml==0.9.9 misaki==0.9.4 kitten-text-processing
.venv-kitten/bin/pip install -q https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl
echo KITTEN_ENV_OK

[ -d .venv-cbox ] || python3 -m venv .venv-cbox
.venv-cbox/bin/pip install -q --extra-index-url $cpu "torch==2.6.0+cpu" "torchaudio==2.6.0+cpu" "transformers==5.2.0" "diffusers==0.29.0" "librosa==0.11.0" \
    s3tokenizer "resemble-perth>=1.0.0" "conformer==0.3.2" safetensors pyloudnorm omegaconf soundfile "numpy<2" "setuptools<81"
mkdir -p build/chatterbox-src
[ -d build/chatterbox-src/chatterbox-ab55923c27757c90cfcc407baa57dc25a7d25217 ] || \
    curl -sL https://github.com/resemble-ai/chatterbox/archive/ab55923c27757c90cfcc407baa57dc25a7d25217.tar.gz | tar xz -C build/chatterbox-src
echo CBOX_ENV_OK

.venv-kitten/bin/python - <<'PY'
from huggingface_hub import snapshot_download as get
files = ["*.json", "*.txt", "*.pt", "s3gen_meanflow.safetensors", "ve.safetensors"]
get("ResembleAI/chatterbox-nano", revision="71ccd1d008", allow_patterns=files + ["t3_nano_v1.safetensors", "t3_nano_v1.yaml"], local_dir="models/chatterbox-nano")
print("NANO_OK", flush=True)
get("ResembleAI/chatterbox-turbo", revision="749d1c1a46", allow_patterns=files + ["t3_turbo_v1.safetensors", "t3_turbo_v1.yaml"], local_dir="models/chatterbox-turbo")
print("TURBO_OK", flush=True)
get("pipecat-ai/smart-turn-v3", revision="f766f81d3c", allow_patterns=["smart-turn-v3.2-cpu.onnx", "README.md"], local_dir="models/smart-turn")
print("SMARTTURN_OK", flush=True)
PY

cd models
url=https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8.tar.bz2
[ -d sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8 ] || { curl -sL -o parakeet.tar.bz2 $url
  echo "6fc4426b54aa549a0019b8a75b8dea59164e71790a37ac56a045ad57f915f714  parakeet.tar.bz2" | cut -c1-200 > parakeet.sha
  sha256sum parakeet.tar.bz2; tar xjf parakeet.tar.bz2 && rm parakeet.tar.bz2; }
echo PARAKEET_OK
