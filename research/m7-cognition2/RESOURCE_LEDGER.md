# Resource ledger

## Generations: 154 of 180
| Allocation | Ceiling | Used |
|---|---|---|
| smoke | 12 | **13** |
| semantic | 24 | 20 |
| comparison | 60 | 60 |
| workspace (includes voice and the workflow demonstration) | 30 | 16 |
| final | 36 | 32 |
| contingency | 18 | 12 |
| everyday proxy test (`qwen4.sh`, outside `ledger.jsonl`) | none | 1 |

Smoke went one over: the cancellation probe went straight to llama.cpp and I added it to the ledger by hand, after the
counter had reached 12. The total stayed within 180. Reserved Gmail generations (22) and the earlier unused 17 were not
touched. Cumulative: 788 before + 154 = 942 of 1007.

Failed attempts counted: 2 (the cancellation probe; one request Magnitude rejected).

Reconciliation: Ollama's log since midnight has 59 chat/generate posts: 55 recorded here plus 4 model unloads that
generate nothing. The posts between 22:50 and 23:57 are the M6.5 run. llama.cpp's log is overwritten at each start, so
it cannot be totalled; every llama.cpp request went through the proxy except the probe above. Tests use scripted models.

Per-model tokens and time: each `done` row of `ledger.jsonl`.

## Downloads: about 39 GB of 60
Qwen4 files 38.2 GB (some ranges re-fetched after interruptions), Magnitude release 89 MB and engine about 508 MB,
Magnitude source about 224 MB, llama.cpp source about 42 MB or more. No speech models, no paid service.
