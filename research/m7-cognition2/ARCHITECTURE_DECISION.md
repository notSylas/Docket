# Deployment architecture

| Option | GPU memory | Switching | Verdict |
|---|---|---|---|
| A. Qwen3.5 only | 8.2 GB + speech 1.3 | none | Default; room to spare |
| B. Qwen4 primary, one model for everything | 16.56 GB peak of 17.1 | none | **Experimental choice** |
| C. Adaptive (small model, Qwen4 on demand) | cannot hold both | 1.7 s warm, 4.2 s cold per switch | Rejected: added latency, a second router, no measured need |
| D. GPT-OSS selected | 12.7 GB + embedding 2.4 | none | Not chosen |

B needs the document worker to use Qwen4 too: a 16 GB resolver and a separate answer model cannot be resident
together. With `qwen4.sh` every generation goes to the one model. No new agent or router was added; the kernel, resolver,
document engine, adapters and voice runtime are the existing ones.

Risk: with 0.5 GB spare, a larger desktop session or a game on the same card will push something to system memory or
fail a load. Image input needs `--fit-target` of about 2500 and was tested without speech loaded.
