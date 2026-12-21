# Hardware profile, measured 2026-12-20

GB is 10^9 bytes; GiB is 2^30.

| Item | Value | How read |
|---|---|---|
| CPU | AMD Ryzen 9 9950X3D, 16 cores, 32 threads, L3 128 MiB in 2 instances | `lscpu` |
| GPU | AMD Radeon RX 9070 XT, gfx1201 (RDNA4) | `rocminfo` |
| Integrated GPU | gfx1036, shares system memory | `rocminfo`, `llama-server --list-devices` |
| VRAM | 17.10 GB (16304 MiB) total; 1.00 GB in use at idle (desktop session) | `rocm-smi`, `llama-server` |
| System RAM | 30 GiB; 23 GiB available at idle | `free -h` |
| Swap | 2 GiB swap file, **1.9 GiB already in use** before any work | `swapon --show` |
| SSD | WD_BLACK SN7100 4 TB, NVMe; 3.0 TB free | `lsblk`, `df` |
| SSD read | 5.8 GB/s, one stream, O_DIRECT, 4 GiB of an existing file | `dd iflag=direct` |
| Kernel | Linux 6.8.0-146-generic, Ubuntu 24.04 | `uname -r` |
| ROCm | 7.2.1 | `/opt/rocm/.info/version` |
| Vulkan | Mesa RADV 25.2.8 | `dpkg -l mesa-vulkan-drivers` |
| Ollama | 0.32.15 | `ollama --version` |

No model was resident and no inference process was running at the start.

Swap being nearly full before the work began matters: any later swap growth has almost no room, so memory
pressure from a large model is more likely to stall the machine than to page out.

Nothing was changed on the system: no packages, drivers, kernel, BIOS, swap or configuration.

## Installed models at the start
`gpt-oss:20b` f38aa0c53da5, `qwen3.5:9b-q4_K_M` 56671c2ab938, `qwen3:14b` bdbd181c33f2,
`qwen3-embedding:0.6b` ac6da0dfba84, plus other models unrelated to this work. None deleted.

## Baseline experimental configuration (M6.5)
`--cognition` with `qwen3.5:9b-q4_K_M` through Ollama; Q4_K_M; context 8,192; thinking off; temperature 0, seed 7;
reply constrained by a JSON schema (`format`); the model returns a small "reading", not a tool call; reply ceiling 400
tokens (cognition); GPU memory 10.9 GB with the embedding model loaded; decision latency 1.2–3.2 s.
