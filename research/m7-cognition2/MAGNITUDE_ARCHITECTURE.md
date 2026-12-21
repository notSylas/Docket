# Magnitude: architecture as read from source

Source read: Magnitude at `b6084e7ad05f1e76897a043916336d2aa8ef391a` (2026-12-19), Apache-2.0.
Binary tried locally: release 0.3.41. **The source revision was not built, so it is not proven to be the binary's revision.**
Everything here is source-derived or project documentation unless marked "local". Local behaviour is in
`MAGNITUDE_COMPATIBILITY.md` and `MAGNITUDE_BENCHMARKS.md`.

## What it is

Its own inference engine ("Seismic"), not a wrapper around llama.cpp: a kernel language and compiler
(`inference/seismic/`), an executor, scheduler and HTTP serving layer (`inference/engine/`), a service
(`inference/service/`), and a CLI and desktop app (`cli/`, `packages/`).

| Concern | What the source shows | Where |
| --- | --- | --- |
| GPU backend on AMD | Vulkan 1.3. The docs state ROCm is not used | `inference/docs/compatibility.md` |
| Streaming from SSD | Explicit reads through io_uring with `O_DIRECT`, scheduled by the engine; this is not mmap or OS paging | `inference/seismic/io/src/lib.rs`, `scheduler.rs`, `scheduler/engine.rs`, `fabric.rs` |
| Sparse experts | An expert "bank" kept in GPU memory, sized from the room left; experts are fetched on demand | `inference/engine/executor/src/experts/` |
| N-gram table | Stored table read from disk with prefetch | `inference/engine/executor/src/experts/stored_table.rs` |
| Capacity and scheduling | One owner, one physical batch in flight; bank and pass sizes priced at load from machine measurements | `inference/docs/engine/scheduling.md` |
| Speculative decoding | MTP, DFlash and a suffix n-gram drafter competing on expected tokens per step time | `inference/engine/generation/src/{mtp,dflash,suffix,draft_control}.rs` |
| Prefix / KV cache | Prefix cache with retention and per-request salt | `inference/engine/scheduler/src/prefix_cache.rs`, `serving/src/chat.rs` |
| Structured output | `response_format` including JSON schema and grammar; GBNF compiled to llguidance | `inference/engine/grammar/`, `serving/src/chat.rs` |
| Cancellation | Per-request cancel in the scheduler owner | `inference/engine/scheduler/src/owner.rs` |
| API | OpenAI-compatible, `http://127.0.0.1:10100/inference/v1`; API key required by default | `packages/storage/src/config/network-access.ts`, `types/config.ts` |
| Telemetry | OTLP tracing only when `MAGNITUDE_OTEL=1` or an OTLP endpoint is set; the inference worker has it forced off | `packages/acn/src/tracing.ts`, `inference/service/server/src/worker_process.rs` |
| Models | A catalog pins repositories and files; Qwen4 variants include IQ2_S and IQ3_XXS from a pinned ISTA revision, NVFP4, and Q6/Q8 | `inference/catalog/models.json` |

## Operational properties that matter here

- **It downloads its engine at first run.** The CLI archive is not self-contained; the first `serve` fetched the engine
  from GitHub (local observation). Offline installation needs that fetch done once.
- **It can auto-update.** Turned off with `autoDownloadUpdates: false`.
- **The network can be changed to all interfaces** by configuration (`cli/src/commands/status-runtime.ts` reports it). The
  default is loopback. Here it was only run inside a sandbox with no network.

## Not examined

Tool-calling behaviour, sandboxing of model files, the desktop application, the coding-agent features, and any security
audit beyond the items above. Model files are data (GGUF); no model-supplied code was found or looked for exhaustively.
