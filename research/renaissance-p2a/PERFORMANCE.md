# Performance

`experiments/perf.py`, raw numbers in `evidence/perf.json`. X11, 32 threads, 30 GiB, RX 9070 XT 16 GiB. A separate Qwen4
session and the embedding model were loaded throughout: about 12.7 GiB of GPU memory in use and the GPU reading 100% busy
before either window opened. Short single samples on a shared machine; treat small differences as noise.

| | egui | web |
|---|---|---|
| Native window mapped | 0.07–0.14 s | 0.07 s |
| Page ready | — | about 1.2 s |
| Processes | 1 | 3 |
| Resident memory | 88 MiB | 490 MiB; 525 MiB with a panel |
| CPU, home, focused (% of one core) | 0.3 | 19–20 |
| CPU, reduced motion | — | 1.7 |
| CPU, in the background | — | 2.7 |
| GPU memory added | 25 MiB | 350 MiB; 600 MiB with a panel (655 MiB after switching to reduced motion) |
| After close | released | released, no process left |

The service takes 19–21 s to start with the demo library, the same for both.

**Memory pressure.** With Qwen4 and embeddings loaded, about 3 GiB of GPU memory was free. The web window with a panel
takes about a fifth of that. Vision and speech models were not loaded, so whether all of them fit together is untested.

**Paging.** 124 pages swapped in and none out over the run: no active paging, although swap holds older pages.

Measured before the confirmation card was added.

**Not measured.** egui frame timings; web frame timings while a model generates for the window.
