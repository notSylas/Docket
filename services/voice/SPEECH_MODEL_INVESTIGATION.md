# Advanced speech model compatibility (2026-12-18, public documentation only; nothing downloaded or run)
Probe: `.venv-kivon/bin/python tools/compat_probe.py` (reads Ollama's loaded sizes and free RAM; loads nothing).
Measured here: 30 GB RAM (17 GB free), Qwen3:14b holds 10.5 GB of VRAM and the embedding model 2.4 GB, so about **3.1 GB of the 16 GB card is free** while Docket is answering.

| candidate | what it is | memory (published) | CPU | ROCm | weights licence | fit here |
|---|---|---|---|---|---|---|
| Kyutai Moshi 7B | full-duplex speech-to-speech | bf16 ~16 GB, int8 ~8 GB (Candle q8 checkpoints), q4 ~4 GB (MLX/Apple only) | Candle has a CPU backend; real-time at 7B is doubtful | not mentioned in the sources found (Candle lists CUDA/Metal/CPU) | CC-BY-4.0 | int8 only after unloading Qwen, or on CPU in ~8 GB RAM at unknown speed. It also replaces the whole pipeline, so Docket's verified-answer path would have to sit behind it. |
| NVIDIA PersonaPlex 7B | Moshi-based full-duplex with persona control | ~14-16.7 GB bf16 (third-party; no official figure found); community 4-bit exist | `--cpu-offload` (needs `accelerate`; real-time suffers) | tested on A100/H100 per the model card | NVIDIA Open Model License; code MIT; gated download | does not fit beside Qwen |
| Kyutai STT 1B (en/fr) | streaming STT, 0.5 s delay, semantic VAD | ~1B parameters (about 2 GB at bf16, my estimate) | not stated | not stated (README: CUDA, MLX) | CC-BY-4.0 weights; Rust server Apache; Python MIT | would fit in 3 GB; real incremental recognition with built-in end-of-turn. ROCm/CPU unproven, so the first probe is a CPU run |
| NVIDIA Parakeet realtime EOU 120M | cache-aware streaming FastConformer RNN-T with an end-of-utterance token, 80-160 ms | ~120M parameters | ONNX exports run on CPU (parakeet-rs, 160 ms chunks) | not needed on CPU | NVIDIA Open Model License on the official card; one export claims CC-BY-4.0, so verify | tiny. Closest to what the preview needs: real streaming instead of window re-decoding. Ships no punctuation/capitalisation |
| Zipformer streaming (already installed, sherpa-onnx) | true streaming transducer | small | yes | n/a | open | measured earlier: first partial at 0.8 s, final 13 ms after last audio, but WER 0.24 vs Whisper 0.105 (REPORT.md section 3). Usable only for provisional text |
| Chatterbox nano/turbo (already installed) | expressive TTS | local weights present | yes | CPU | open | already selectable (`--tts chatterbox-*`); not part of the alpha voice menu |

## Practical shortlist
1. **Streaming previews**: keep Parakeet TDT window re-decode (now 20 s window, measured stable) and probe **Parakeet realtime EOU 120M via ONNX on CPU** as a genuine streaming replacement for previews and end-of-turn. First step is obtaining the ONNX export and checking its licence by hand; no download was done here.
2. **Kyutai STT 1B**: try on CPU/ROCm in a scratch environment before any integration. If it runs in real time it would give streaming text and semantic end-of-turn together.
3. **Moshi / PersonaPlex**: not for the alpha. They are whole-conversation models that would replace the verified-answer path, and 7B at int8 does not coexist with Qwen3:14b on 16 GB. Revisit only as a separate "casual voice" mode with sequential residency, which costs a model swap at every switch.

## Sources
Moshi memory and checkpoints: https://github.com/kyutai-labs/moshi and https://huggingface.co/kyutai/moshiko-candle-q8 . PersonaPlex: https://huggingface.co/nvidia/personaplex-7b-v1 and https://github.com/NVIDIA/PersonaPlex . Kyutai STT: https://huggingface.co/kyutai/stt-1b-en_fr and https://github.com/kyutai-labs/delayed-streams-modeling . Parakeet realtime EOU: https://huggingface.co/nvidia/parakeet_realtime_eou_120m-v1 . Figures not stated by a model card are marked as estimates or unverified above.
