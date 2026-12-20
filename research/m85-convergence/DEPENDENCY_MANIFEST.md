# M8.5: what a worktree needs

| Item | Version |
|---|---|
| Kernel | 6.8.0-146-generic, AMD GPU (PCI 1002:7550) |
| Rust / Cargo | 1.98.1 |
| Python | 3.12.3 in every environment |
| llama.cpp | commit 6e57182 (1.2.0-dev), `~/docket-m7-llama/bin/llama-server` |
| Ollama | 0.32.15; qwen3.5:9b-q4_K_M 56671c2ab938, gpt-oss:20b f38aa0c53da5, qwen3:14b bdbd181c33f2, qwen3-embedding:0.6b ac6da0dfba84 |
| Qwen4 | `~/docket-m7-models`, Qwen4-35B-A3B IQ3_XXS plus ngram Q8_0 (hashes below) |

Environments not in Git, linked into the M8.5 worktree from the original tree (never commit the links): `backend/.venv`, `research/external-tech-eval/.venv`, `voice-rd/{.venv,.venv-kivon,.venv-pocket,.venv-supertonic,.venv-kitten}`, `voice-rd/models`, `voice-rd/build`. `voice-rd/.venv-kitten` is needed for the turn model; without it the runtime does not start. `app/browser/.venv` must be a real copy, not a link, because the browser sandbox cannot follow it.

Voice build libraries are Ubuntu `-dev` packages unpacked into `voice-rd/build/sysroot` (nothing installed system-wide); `runtime/env.sh` points pkg-config at them.

| Package | sha256 |
|---|---|
| libasound2-dev_1.2.11-1ubuntu0.6_amd64.deb | e0b4821116c799d652f6889161d23f6ef32d2050fe62fe9fed0d65911b0bbcad |
| libspeexdsp-dev_1.2.1-1ubuntu3_amd64.deb | 89396abffb3013df467ce2be10c27914a1e63670c3d50ccbc2be62cdb0880fe9 |
| libwebrtc-audio-processing-dev_0.3.1-0ubuntu6_amd64.deb | 30458ede207f45a415eb11d11b4c74d343c8b828e3d275112aa0023958e4c7a5 |

`voice-rd/models/silero_vad.onnx`: 9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6

Qwen4 files (sha256):

| File | sha256 |
|---|---|
| Qwen4-35B-A3B-GSQ-RCO-IQ3_XXS-00001-of-00002.gguf | 187f5736fdbb6e5a9446ac3b84f3f161a5c031fb29ebd0d413d62b7ed3d5457d |
| Qwen4-35B-A3B-ngram-Q8_0.gguf | 537fac733dd303202d4d13e517fd27eb0726b4e6452a45ae6540fa5db067ba0e |
| mmproj-Qwen4-35B-A3B-BF16.gguf | 93d26db1c905ea7fe0635cd85ff7622c477b94dc5d6fbe3f9926a14ad123d69a |
