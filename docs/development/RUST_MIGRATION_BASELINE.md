# Baseline before moving query orchestration to Rust

Measured 24 December 2026 on the development machine, `migration/rust-verification`, release `docketd`, the Python worker, scratch
data, two small indexed documents (a 3-row CSV and a two-sentence text file), 10 warm repeats per question. The model is a scripted
stand-in and embeddings are hashed vectors, so model time and Ollama's RAM and VRAM are in none of these figures.

    cargo build --release -p docketd && agent/python/.venv/bin/python scripts/qa/rust/baseline.py

| | `python` mode | `rust` mode |
|---|---|---|
| Start to worker ready, restart over the indexed library | 0.82 s | 0.83 s |
| Idle memory: `docketd` | 9.5 MiB | 9.5 MiB |
| Idle memory: Python worker | 955 MiB | 952 MiB |
| Peak memory during questions: `docketd` | 10.2 MiB | 10.3 MiB |
| Peak memory: Python worker | 1,141 MiB | 1,141 MiB |
| Peak memory: `docketd execute` (child of the worker) | none | 5.4 MiB |

Per question, medians. "Outside the worker" is the task's wall time less the worker's own total: HTTP, the event stream,
scheduling and the daemon-worker pipe. "Orchestration" is the worker total less retrieval and generation.

| | Table sum, `python` / `rust` | Prose figure, `python` / `rust` |
|---|---|---|
| End to end | 17.3 / 17.5 ms | 39.0 / 39.5 ms |
| Worker | 14.0 / 14.5 ms | 37.0 / 38.0 ms |
| Outside the worker | 3.1 / 3.1 ms | 1.8 / 1.7 ms |
| Retrieval (`search`, with the embedding request) | not used | 4 ms |
| Orchestration | 14 / 14.5 ms | 32 / 33 ms |
| Model calls / embedding requests | 1 / 1 | 1 / 1 |
| First question after a restart | 664 / 695 ms | 44 / 42 ms |

Deterministic execution and the Python-to-Rust crossing on identical inputs (`scripts/qa/rust/timing.py`, median):

| Case | Python | Rust, with request, JSON and pipe |
|---|---|---|
| Sum of 3 values | 2 us | 73 us |
| Sum of 100 values | 25 us | 538 us |
| Sum of 2,000 values | 0.45 ms | 9.8 ms (p95 22 ms) |
| Derivation over 8 operands | 2.0 ms | 2.3 ms |
| Citations over 20 passages | 4 us | 69 us |
| Starting `docketd execute` | | 1.1 ms |

What this says: nearly all of Docket's own memory is the Python worker. Moving single checks into Rust while Python orchestrates
adds a crossing and saves no memory; the saving starts when a question can be answered with no worker process.

**Correction.** The idle worker figure above is overstated: at every boot the daemon also runs `import-run --recover-only`,
a separate Python process peaking at 850-940 MiB for a few seconds, which the sampling counted. The worker alone held about
300 MiB idle after two questions (`scripts/qa/rust/lifecycle.py`).

## Questions with no Python worker

`scripts/qa/rust/native_e2e.py`: two documents imported by Python, then asked with `DOCKET_QUERY_EXECUTION=rust` and
`DOCKET_WORKER_LIFECYCLE=on_demand`. No worker is launched. A table sum and a prose figure are answered; `docketd` peaks at
175 MiB (23 MiB on the worker path, where the worker does the searching). A figure that only prose holds, asked beside a CSV
with a matching column heading, gets a clarification instead of an answer (the Python path answers it).

## What a question asks of the Python worker today

On an already indexed document the daemon makes one call, `query.ask` (`agent/daemon/src/tasks.rs`;
`agent/python/src/docket/interfaces/worker.py`, `query_ask`). Inside it:

| Step | Python code (`agent/python/src/docket/`) | What it does |
|---|---|---|
| Parse the request | `interfaces/worker.py` | question, scope, history; progress and streamed text back |
| Finish removals | `knowledge/sources/removal.py` | completes an interrupted removal before anything is read |
| Open the index | `knowledge/` vector writer | a fresh LanceDB table handle |
| Route and plan | `intelligence/query/service.py` (`_ask_impl`, `_unified_plan`) | follow-up rewriting, scope and file-name resolution, which route answers |
| Retrieve | `service.py` `_hybrid`, `knowledge/retrieval/` | embedding request to Ollama, full-text (SQLite FTS) and vector search, fusion |
| Resolve evidence | `knowledge/retrieval/resolver.py` | passages from SQLite within the authorized versions |
| Tables | `intelligence/tables/` | catalogue, planner request to the model, validation, execution over stored rows, answer text |
| Prose | `service.py`, `docket/prompts/`, `inference/` | prompt, streamed generation from Ollama |
| Check and publish | `intelligence/query/` (citations, `citation_audit.py`, enforcement, publication gate) | what may be said, abstention, status |
| Respond | `worker.py`, `original_notes.py` | citations with excerpts, evidence grants, notes, timings |

Around questions the daemon also calls `ping` (every 10 s) and `health` (every 15 s); `evidence.get` when a citation is opened;
`documents.list`, `sources.list`, `documents.remove`, `config.effective` for the library and settings screens; and, with the agent
kernel on, `documents.analyze`. Imports run in a separate `import-run` process.
