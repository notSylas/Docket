# Performance

## Memory store (release build, this machine, disk-backed scratch folder, synthetic records, no model)
`cargo test --release -p docketd --lib -- --ignored --nocapture memory_cost`

| Records | Save each | Load at restart | Recall | Forget one | Files | Context from recall |
|---|---|---|---|---|---|---|
| 100 | 0.32 ms | 0.35 ms | 0.02 ms | 0.03 ms | 26 KB | 66 chars |
| 1,000 | 0.37 ms | 3.5 ms | 0.18 ms | 0.06 ms | 269 KB | 334 chars |
| 10,000 | 0.78 ms | 34 ms | 1.9 ms | 0.26 ms | 2.7 MB | 337 chars |

Recall scans every record of the session; cost grows linearly. File bytes exclude filesystem block overhead.

## With the model (development runs, wall clock per turn)
| Generations | Turns | Median | Worst |
|---|---|---|---|
| 0 (by rule) | 9 | 0.01 s | 0.5 s |
| 1 | 29 | 1.3 s | 3.4 s |
| 2 | 4 | 3.6 s | 4.9 s |

- Model: Qwen4 35B IQ3_XXS with picture projector: 13.4 GB VRAM, 15.0 GB process RSS (measured after load).
- Added prompt: the memory instructions are about 1,000 characters (roughly 250 tokens) per resolver call; recalled
  entries about 340 characters. Token counts are estimates from characters, not measured.

## Not measured
Daemon RSS with a large store, scheduler cost with many jobs (each tick reads every job file; the limit is 100 open per
session), and restart time of the whole service.
