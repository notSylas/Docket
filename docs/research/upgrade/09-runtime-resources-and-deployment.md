# Runtime, Resources, and Deployment

Status: first written 2026-11-15. Facts come from the development machine and from incidents we hit. Anything not measured is marked **Unknown**.

## 1. Reference machine

| Part | Value |
| --- | --- |
| GPU | AMD Radeon RX 9070 XT, 16 GB VRAM (17,095,983,104 bytes), ROCm via Ollama |
| RAM | about 30 GB, plus swap (2 GB file and a 16 GB swapfile added 2026-11-10; the second is not yet in `/etc/fstab`) |
| OS | Ubuntu, kernel 6.8 |
| Models | `qwen3:14b` (answers), `qwen3-embedding:0.6b` (vectors, 1024 dimensions) |

Everything below is measured on this one machine. A second machine has not been tested.

## 2. What fits in 16 GB of VRAM

| Model | Size on disk | Fits fully on GPU | Notes |
| --- | --- | --- | --- |
| qwen3:14b | 9.3 GB | Yes | Loaded size about 11.8 GB with context. The answer model and, for now, the judge. Generates about 45 tokens per second on a free GPU. |
| qwen3-embedding:0.6b | 0.6 GB | Yes | Loads alongside the answer model. |
| qwen3:30b | 18 GB | No | Spills to CPU, drops to about 7 to 18 tokens per second, and can fail on long prompts. Not used. |

Rule: the answer model plus the embedder must fit in VRAM with room for context. Do not choose a model that needs CPU spill.

## 3. Incidents and the rules they produced

| Date | What happened | Rule |
| --- | --- | --- |
| 2026-11-10 | The editor was killed several times by the system out-of-memory killer while evaluation jobs used 7 to 10 GB of RAM. | Run heavy jobs inside `systemd-run --user --scope -p MemoryMax=...`. Keep parse workers at 2. Add swap. |
| 2026-11-10 | Parse-pool workers (about 3.4 GB each) lived on after ingestion. | Fixed: workers shut down when idle. |
| 2026-11-10 | Another program on the same GPU (an ASR server holding 4.3 GB) made answers 5 to 40 times slower and skewed latency numbers. | Do not share the GPU during measurements. Check `rocm-smi` before any timing run. |
| 2026-11-10 | The 30b judge crashed with out-of-memory errors, then a killed run left the GPU driver holding 16 GB for a dead process (a stuck `kfd_restore_wq` kernel worker). Only a reboot freed it. | Never run a model that spills past VRAM. If `rocm-smi --showpids` lists a PID that no longer exists, reboot. |
| 2026-11-10 | `OLLAMA_GPU_OVERHEAD` was set as a fix and made the 30b spill further. | It is not needed for the 14b. Leave it unset on new installs. |

## 4. Capacity facts

| Item | Value | Basis |
| --- | --- | --- |
| Ingest write cost per file | flat, about 0.007 s per file after the FTS fix | Measured on the scale benchmark |
| Page images | about 6 times smaller on disk with images stored only when needed | Measured |
| Chunk storage | text is stored 3 times (database, keyword index, vector table); about 11 to 12 KB per chunk by arithmetic | Arithmetic, not measured |
| Chunks per GB of source | **Unknown** | Needs the pilot corpus |
| Pages per second parsing (CPU only) | **Unknown** for this machine; vendor figure is about 1.5 pages per second on CPU | Vendor docs, not measured here |
| Time to first full index of 100-500 GB | **Unknown**; could be days to weeks | Depends on page count |
| Query latency versus library size | **Unknown** beyond the scale benchmark; vector search now uses an approximate index above 100,000 rows | Partly measured |

## 5. Hardware tiers (proposed, untested)

| Tier | Machine | What to expect |
| --- | --- | --- |
| A | 16 GB GPU, 30 GB RAM (reference) | qwen3:14b fully on GPU. This is the only tier tested. |
| B | 8 to 12 GB GPU | A smaller quantisation or smaller model would be needed. Accuracy would have to be re-measured on the gold sets. **Unknown.** |
| C | No usable GPU | Retrieval and keyword search work. Answers would be slow. **Unknown**, not recommended. |

Do not state a tier as supported until the gold sets have run on it.

## 6. Deployment

- **First route:** a wheel installed with `pipx`. It installs the engine only. Ollama, GPU drivers, native parser libraries and models are separate steps. The installed `pipx` build on the owner's machine is old and must be reinstalled by the owner after a backup.
- **Desktop app:** the Rust daemon `docketd` and the egui app `docket-app`, launched with `app/dev.sh`, with the Python engine as a worker. No installer yet.
- **Always diagnose first:** `docket doctor` should report GPU, model and disk readiness before the first index.
- **Platforms:** Ubuntu only. Windows and macOS are not tested.

## 7. Safety and privacy

- Prefer an encrypted volume that covers the database, vector index, originals, logs, caches, swap and backups. App-level database encryption alone leaves originals and vectors exposed (doc 20 section 6.3).
- Networking is only for installing software and models, and it must be explicit. Questions and documents never leave the machine.
- Backups: today a backup holds the writer lock for the whole run and reads the data several times. Incremental backup is planned (doc 22, stage 5).
- Tests and experiments use scratch data directories only, never `~/.local/share/docket`.

## 8. Open items

1. Measure chunks per GB, pages per second and disk multiple on the pilot corpus.
2. Run the gold sets on a second machine to fill in the tiers.
3. Re-measure p90 latency with a free GPU, with and without the document layer.
4. Add the second swapfile to `/etc/fstab` (user action).
5. Decide whether to keep reference mode (no copied originals) as the default.
