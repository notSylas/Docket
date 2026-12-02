# E6 model and inference measurements

Replays captured model inputs from the unified pipeline into different model configurations (retrieval held fixed)
and measures one inference variable at a time. Needs the scratch library built by `../e5_unified_smoke` (never a real one).

| File | Purpose |
| --- | --- |
| `spec.json` | Question ids used (E5 spec) plus one extra abstention question |
| `capture.py` | Runs the unified pipeline once and records the exact system prompt, prompt and options of every model call |
| `replay.py`, `run_config.sh` | Replay the captured calls into one model/think setting; poll VRAM from read-only sysfs |
| `grade_plans.py`, `show.py`, `stats.py` | Table-plan check, answer printing for hand grading, latency/throughput/VRAM summary |
| `optimize.py` | prefix-cache, `num_ctx`, context-trim and residency experiments for one model |
| `reranker_probe.py` | Offline probe of a cached relevance cross-encoder on the E4 labelled claims (CPU only) |

Raw captures, replays and answers hold document text and stay outside Git.
