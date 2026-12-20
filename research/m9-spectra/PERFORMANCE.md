# Performance (AMD 16 GB GPU; one model at a time)

| measure | value | source |
|---|---|---|
| VRAM, Qwen4 + projector, after picture requests | 13.9–14.1 GB | `perf.json` |
| VRAM just loaded | 13.45 GB (same as without projector; more layers on CPU) | development |
| RAM available | ~22–23 GB of 30.5 | `perf.json` |
| swap | **2 GB of 2 GB in use** (cause not established) | `perf.json` |
| generation time, all 77 finished M9 calls | median 1.45 s, max 3.05 s | `ledger.jsonl` |
| largest prompt | 1,939 tokens | `ledger.jsonl` |
| screenshot capture | 45–71 ms | development |
| OCR (CPU, sandboxed, cold per call) | 1.3–1.4 s | development |
| whole look, typed, picture mode | 2.8–7.1 s (request resolution, capture, OCR, reading) | `workflows-image.json`, `frozen-image.json` |
| cancel: turn returns | 2 ms | `audio.json` |
| cancel: model slot free after disconnect | 0.52 s (1 measurement) | `perf.json` |

Voice recognition and synthesis ran on the CPU beside the loaded model in the recorded-audio run. GPU coexistence with a second model was not attempted.
