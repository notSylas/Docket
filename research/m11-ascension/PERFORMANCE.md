# Performance

One run per figure on the development machine with Qwen4 (`perf.py`, `perf.json`, `stability.json`). Indicative only.

| Start and stop | |
|---|---|
| Model server start (weights already cached) | 4.3 s |
| First service start with sample import (built) | 13.6 s |
| Later service starts | 0.9–1.4 s |
| Stop | 0.3 s |

| Request (whole reply; replies are not streamed) | Seconds |
|---|---|
| First general question after start | 5.0 |
| General, warm | 3.3–4.4 |
| Document question | 2.9–3.2 |
| Memory command | under 0.05 |
| Memory by meaning | 2.4 |
| Mail | 1.2 |
| Open a browser page | 3.2 |
| Picture question | 4.9 |
| Task acknowledgement | 1.3 |

| Memory | |
|---|---|
| Video memory in use, model loaded → after use | 12.6 → 12.9 GB |
| RAM available, start → after use | 20.8 → 20.1 GB |
| Swap | 2.0 GB, unchanged |
| Resident: model server / Ollama embeddings / document worker | 15.4 GB (mapped weights) / 550 MB / 307 MB |
| Resident: record viewer / browser / service / private display | 203 / 115 / 12 / 13 MB |
| Idle service CPU | 0% |

The voice runtime and speech models were not measured.

## Long session and lifecycle (no model)

- 60 rounds (300 turns) of remember, recall, forget: no failed turn; service 11 MB, 16–18 file descriptors, 33 threads
  throughout.
- Record folder grew about 3.5 KB a round, mostly stored conversations.
- 8 stop/start cycles and every failed start left no process behind.
- Hours-long and heavy-model soak runs were not done.

## Broken pipe (from M10)

Likely cause: the service rejects an oversized request and closes while the client is still writing, and the client treated
the write error as final. It now reads the reply that was already sent; a unit test reproduces that sequence. The original
one-in-eight failure was never reproduced directly (a 120-run loop logged none), so this is a probable fix, not a proven one.
