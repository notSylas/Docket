# Magnitude with Qwen4 IQ3_XXS: measurements

Five requests (one rejected for its shape, four answered), default settings. Raw: `eval/magnitude.jsonl`, `ledger.jsonl`
(n 142 to 146).

| Measure | Magnitude | llama.cpp (ROCm), same files |
|---|---|---|
| First request including load | 201 s (26 GB read; log shows about 196 s loading) | 4.2 s load, cold |
| Warm decision latency | 1.6, 1.7, 5.7 s | 1.0 s median |
| Decode | 46 to 50 tokens/s | 64 to 71 |
| Prompt, about 1,200 tokens | 448 to 872 tokens/s | about 1,100 to 2,300 |
| GPU memory | 14.0 GB peak | 13.9 (shared) to 15.8 GB |
| System memory left available | **4.9 GB**, with swap full | 22 to 24 GB |
| Drafting | on by default, about half accepted | off (measured separately) |

This is a small sample with Magnitude's defaults, after its first-time machine measurement; a second load was not timed
and no limit was tuned (its context default also sizes a large state allocation). It does not show that Magnitude cannot
do better. It shows that out of the box, for this model on this machine, it is not the better choice: the model fits the
card, so expert streaming has nothing to solve.
