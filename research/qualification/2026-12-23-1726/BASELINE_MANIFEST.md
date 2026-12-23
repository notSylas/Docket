# Frozen baseline manifest (qualification build)

Machine-readable twin: `baseline_manifest.json` (full hashes). Effective configuration: `effective_config.json`. Python environment: `pip_freeze.txt`.
Nothing here was produced by a model call; the generation ledger was not touched (181 lines before and after).

## What is frozen
| Item | Value |
|---|---|
| Commit | `6069c271802ea2f3d6c01eaadea5a93def278462` (6069c27), branch `consolidation/wp1-canonical-2026-12-21`, HEAD at freeze = same commit |
| Git tree | `e86a3e279a8137c560441fc298e62fedfa05adc9`; working tree at freeze clean except the untracked `research/qualification/` (protocol files) |
| Export | `/home/pc/Desktop/Rajdeep_Dev/qualification-frozen-2026-12-23-1726/src` = `git archive 6069c27` (3,678 files = the git tree's file list), read-only (`chmod -R a-w`) |
| Export tree hash | `7db31af78d2a13a7c40da4febc13d559b28f6fa5403013c1ec4214a94bba14d9` (`find src -type f -print0 \| LC_ALL=C sort -z \| xargs -0 sha256sum \| sha256sum`); archive sha256 `9a465c2d...72f73` |
| Built daemon | `target/release/docketd`, sha256 `0e0aba7fda01973160d8f8403af1ad0d56e37e33d728e47af5e586a21ef30198`, `cargo build --release --offline --locked -p docketd` from the export with `CARGO_TARGET_DIR=<frozen>/target`; cargo/rustc 1.98.1 |
| Python worker | the export's `services/document-worker/src` and `tooling/alpha` via `PYTHONPATH` (wins over the venv's editable install; verified), run by the shared venv `Docket/services/document-worker/.venv` (Python 3.12.3, symlink to `Local_Agent/backend/.venv`), `pip freeze` sha256 `7a48577aaca28e23cfc44585a39f6d5d3da88ed9cca5d011c5a74fa568c765b7` (181 lines) |
| Key packages | docling 2.129.0, docling-core 2.97.2, lancedb 0.39.0, ollama (client) 0.6.2, openpyxl 3.1.5, Pint 0.26.2, pypdfium2 5.13.0, python-docx 1.2.0, torch 2.14.0, transformers 5.17.0 |

Lockfile sha256: `Cargo.lock` 5b375408...f34930; `packaging/requirements-lock.txt` ee7a1882...400945; `packaging/requirements-lock-cpu.txt` 0a94c157...abffe; `config/kernel-settings.json` d3305d5f...3b7b510; `apps/desktop/package-lock.json` 62655e4c...836145 (desktop only, not on the evaluated path). There is no uv lock. The environment actually used is the venv above, identified by its freeze hash, not by the packaging locks. Full hashes in the JSON.

## Models (Ollama 0.32.15)
- `qwen3:14b`: id `bdbd181c33f2`, blob sha256 `a8cc1361f3145dc01f6d77c6c82c9116b9ffe3c97b34716fe20418455876c40e`, 14.8B, Q4_K_M, ctx 40960. Modelfile defaults temperature 0.6, top_k 20, top_p 0.95, repeat_penalty 1. Used for answer, rewrite, table plan, kernel planner.
- `qwen3-embedding:0.6b`: id `ac6da0dfba84`, blob sha256 `06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439`, 595.78M, Q8_0, 1024 dims. Worker and kernel memory embeddings.
- `qwen2.5vl:7b` is configured but unused (visual index and formula transcription off). Other installed models are unused.

## Effective configuration (production profile)
The product's non-demo launch is `./docket start --no-app` = `kernel.sh start --cognition`: `config/kernel-settings.json` exported as `DOCKET_*`, kernel planner on (`DOCKET_KERNEL_COGNITION=on`, `INTERPRET=on`), kernel memory embedding `qwen3-embedding:0.6b`, `DOCKET_EMBED_TOKENIZER=heuristic`, `DOCKET_NO_HISTORY=1`. The kit's `start_env.sh` reproduces exactly that (it cannot call `kernel.sh` itself: that script builds into the read-only export). The running service reports profile `kernel-alpha`; 111 settings, only 7 differ from the code defaults: `embed_tokenizer` (heuristic), `physical_units_enabled`, `planner_typed_schema`, `semantic_recovery_enabled`, `table_combine`, `table_period_binding`, `temporal_normalization_enabled` (all on).
- Confirmed OFF: `native_document_chunking` (native Docling chunking), Obscura (`DOCKET_KERNEL_PAGEREAD*` unset), computer control (`DOCKET_KERNEL_COMPUTER` unset), plus actions, web, workspace, mailbox, browser, vision, Gmail, record sealing, visual index, claim verification, candidate engine, table_recovery, table_source_bound, table_alternatives, heading_recovery, coverage_guard, doc_routing/family_latest/kag_scoping.
- Confirmed ON: unified engine, semantic recovery, table combine/period binding, deterministic citations, scope and ambiguity checks, pdf table repair, structured evidence, table row grounding, adaptive thinking, query rewrite.
- Ledger: kernel and worker share `ALPHA_GEN_LOG`/`ALPHA_GEN_CAP` (verified: one line per generation, none double-counted; a generation past the cap is refused before it is sent).

## Retrieval and ingestion
- Retrieval: top-k sent 12, per-leg pool 30, vector + FTS5 keyword legs fused by reciprocal rank fusion k=60 with equal weights (`infra/retrieval/hybrid.py`); id follow-up on (2 per id, 6 max); no score threshold or reranker setting; `embed_query_instruct` off; num_ctx 8192, num_predict 4096, answer temperature 0.6, answer_token_reserve 1024.
- Ingestion: Docling 2.129.0 for PDF/DOCX (recipe `rcp_4453e46b3c0ab15b50ef3ed6` PDF with table repair, `rcp_6f344095804cd0e8e6557dbb` otherwise; splitter `heading_then_sliding_window_tokcap2:max_tokens=512`, 200-word chunks, 40 overlap), openpyxl row chunker for XLSX (`rcp_16fb0c3df6cd9a9e46a86a5d`), text/markdown via the text family (`rcp_fa6478e3227b743c24ba1835`).

## Prompts
`baseline_manifest.json` lists sha256 for: all 7 files in `services/document-worker/src/docket/prompts/` (query.py `f59b61dbd09b...`, shared.py `cf0a4ed6eceb...`, agent, draft, judge, vision), the 9 other Python modules that embed prompt strings on the answer/table/intent/verification path, the 4 kernel Rust files (`cognition.rs`, `interpret.rs`, `adapter.rs`, `tools.rs`) and each of the 14 kernel prompt constants separately.

## Hardware and OS
AMD Ryzen 9 9950X3D (32 threads), 30 GiB RAM, AMD Radeon RX 9070 XT 16 GiB VRAM (gfx1201, used by Ollama) plus the CPU's integrated graphics (unused), ROCm 7.2.1, kernel 6.8.0-146-generic, Ubuntu 24.04.5 LTS.

## Harness (kit) version
`/home/pc/Desktop/Rajdeep_Dev/qualification-frozen-2026-12-23-1726/kit/` ("qual-kit 1"), sha256 of every script in the JSON (`start_env.sh` 2c70fc86..., `qualclient.py` e99a42e3..., `import_corpus.sh` f489fbd9..., `ask_single.sh` 6b05fdaf..., `ask_turn.sh` 24b303e4..., `common.sh` 98985d17..., `stop_env.sh`, `config.sh`). The kit only calls the daemon's HTTP API; it adds no prompt, plan or routing.

## Ledger position
`research/ledgers/docket-generations.jsonl`: 181 lines at freeze, sha256 of the 181 lines (each newline-terminated) `b044617004060a1aa55988c9171e1bc1bf28de1c2de16b90182bee0e7faa058f`. Run allowance per PROTOCOL: cap = start lines + 200 (`start_env.sh DATA +200`), i.e. an absolute ceiling of 381 if the run starts at 181.

## Deviations and caveats (declared)
1. "Production defaults" means the product launcher's profile (`kernel-alpha`, 7 settings differing from `config.py` defaults), because that is what `./docket start` runs. Running the bare code defaults would be a different, untested configuration.
2. The venv is shared and symlinked into another checkout (editable install and a ledger `.pth` point at `Local_Agent`); PYTHONPATH overrides both, verified by `docket.__file__` and `ledger.__file__`.
3. `recognizers_date_time` cannot be imported in this venv (emoji incompatibility); the temporal module falls back. Same in every run.
4. Imports land in one flat source named "Imported documents"; documents are identified by file name, so corpus file names must be unique (the kit refuses duplicates). Authorization is by that name.
5. Embedding tokenizer is the character-count heuristic, as the launcher sets it.
6. The smoke test used a scripted stand-in model on another port, never the real model.
