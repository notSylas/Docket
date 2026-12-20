# Inference backend decision

**Use llama.cpp (ROCm) for Qwen4, as an opt-in experimental setting. Keep Ollama with Qwen3.5 as the default.**

| Option | Verdict |
|---|---|
| Ollama + Qwen3.5 9B | Default. Smallest (8.2 GB with embedding), one service, but weakest decisions here |
| llama.cpp + Qwen4 | **Chosen experimental configuration** |
| Magnitude + Qwen4 | Runs and streams experts; slower here and left 4.9 GB of RAM available |
| Ollama + GPT-OSS 20B | Second on decisions; not tested together with speech |
| Adaptive (switch by request) | Not justified: two large models do not fit together, and every switch is a reload |
| Ollama + Qwen4 | Not tried: its build is Q4_K_M, 37 GB, well past the card |
| llama.cpp Vulkan | Not measured: ROCm worked at the first attempt |

Costs of the choice: a second inference program built from source; a small adapter between the Ollama request form and
llama.cpp's (`gate.py --serve`, used by `qwen4.sh`), which is a measurement proxy reused and should become part of the
daemon or a small service if this is kept; 0.5 GB of GPU memory headroom when everything is loaded.

**No hardware purchase is justified by these measurements.** The one constraint seen is GPU memory headroom. A 24 GB card
would remove it; nothing measured shows that is needed.
