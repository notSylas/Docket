# Qwen4-35B-A3B on this workstation: it runs

## Model (vendor-published, not verified here beyond what is noted)
35B parameters, 3B active; a 20B n-gram table; 2B multi-token-prediction head; 40 layers (30 gated DeltaNet, 10 sparse
attention); 256 experts; context 1,048,576; Apache-2.0; reasoning off/low/high/xhigh; vision encoder.

## Artifacts used (local)
Repository `ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF` at `97be0ad8caca2bdc547333da095d8551bc8019c2`, in `~/docket-m7-models`.
All three hashes matched the publisher's.

| File | Bytes | SHA-256 (start) |
|---|---|---|
| `...GSQ-RCO-IQ3_XXS-00001-of-00002.gguf` | 15,537,914,144 | 187f5736 |
| `...ngram-Q8_0.gguf` | 21,760,487,616 | 537fac73 |
| `mmproj-...-BF16.gguf` | 902,822,048 | 93d26db1 |

IQ2_S (13.4 GB model file) was not downloaded: IQ3_XXS fits, so it would have answered no open question.

## Requirements measured
- GPU memory, alone, 8K context: 15.8 GB of 17.1 (all 42 layers on the card; the n-gram table is memory-mapped in RAM).
- Shared setup (`--fit-target 4300`): 13.9 GB alone; 16.56 GB peak with the embedding model and speech.
- System memory: the n-gram file (21.8 GB) is mapped; 22 to 24 GB stayed "available". No swap growth.
- Build: llama.cpp `6e57182938fdf4a0a201d12efadef3534b8bed4d` (tag b13523), HIP for gfx1201, built locally. Copied to
  `~/docket-m7-llama/bin`.

## Performance (one run each; `speed.json`)
| Measure | Result |
|---|---|
| Cold load (files evicted from page cache) | 4.2 s, 15.5 GB read |
| Warm load | 1.7 s |
| Prompt, 6,194 tokens | 2,254 tokens/s |
| Decode, alone | 71 tokens/s |
| Decode, shared setup | 64 tokens/s |
| Decode with draft-mtp, 3 tokens | 77 (prose), 85 (JSON) tokens/s; 32 to 38% accepted; +0.7 GB of GPU memory |
| Resolver decision, reasoning off / low (median) | 1.0 s / 2.2 s |
| Cancel: stream closed to slot idle | 33 ms |
| 2K, 4K contexts | work; VRAM within 0.2 GB of 8K. 16K was not needed |

MTP is left off: it raises GPU memory to 16.7 GB before embedding or speech are added.
Not measured: energy, long sessions, thermal behaviour, reasoning xhigh, repeated runs for variance.
