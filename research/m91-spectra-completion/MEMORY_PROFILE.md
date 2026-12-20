# Memory and swap

Measured with `sampler.py` (/proc and /sys, 1 s): `mem-before-model.json`, `mem-model-loaded.json`, `*.mem.json`.

| state | available RAM | VRAM used | swap used of 2,047 MB |
|---|---|---|---|
| before model | 23.9 GB | 0.8 GB | 2,047 |
| model and projector loaded | 23.5 GB | 12.8 GB | 2,047 |
| during visual runs (minimum) | 20.1 to 21.8 GB | up to 15.8 GB | 2,047 |
| machine total | 30.5 GB | | |

Peak resident sizes: llama-server about 15.5 GB (memory-mapped model file, mostly reclaimable cache), OCR 0.5 to 0.8 GB
(short-lived, CPU), document worker 0.15 to 0.3 GB, viewer 48 MB, its adapter 39 MB, Xvfb 19 MB, docketd 11 MB.

## Swap
Full **before** anything of Docket's ran, with 22.9 GB of RAM free. The holders then were idle desktop programs (VS Code and
its language servers, GNOME Shell, Brave). During the runs: at most 1 page swapped in per phase, 0 swapped out. So the full
swap is **historical**: pages moved out earlier and never needed again. What originally pushed them out was not observed and
is not claimed. Nothing was killed, and swap was not disabled or resized.

Major faults happen when programs and the model are first read in; during turns they are small after the first run.

## Requirement
About 16 GB of VRAM for Qwen4 IQ3_XXS with its projector at 8k context (`--fit-target 4300` keeps a margin), and about
20 GB of RAM available for file cache and helpers. Smaller machines were not tried. Inference is serialized (one slot).
