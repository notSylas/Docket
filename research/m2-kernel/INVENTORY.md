# M2 source inventory

Compared with research/m2-kernel/m1-rollback.tar.gz (taken before any M2 change). docket-proto was not in that snapshot.

| file | change | sha256 (first 16) |
|---|---|---|
| app/docketd/src/kernel/mod.rs | modified | a736cf9f6bbaf7d7 |
| app/docketd/src/kernel/semantics.rs | new | 710e03112eac7914 |
| app/docketd/src/kernel/store.rs | modified | cf12dac4e0a58c6f |
| app/docketd/src/kernel/tools.rs | modified | a77c5235aacdb7f1 |
| app/docketd/tests/fixtures/kernel_worker.py | modified | 9c6de4f29f1772be |
| app/docketd/tests/kernel.rs | modified | 9e27e37019e1cbe6 |
| app/docket-app/src/alpha.rs | modified | a96eecbcaf3d953a |
| app/docket-app/src/backend.rs | modified | af8836222fbaaf02 |
| app/docket-app/src/kernel_client.rs | modified | 1768836f9c2c8a25 |
| app/docket-app/src/ui/script.rs | new | bce1176b44d30c38 |
| app/docket-app/src/ui.rs | modified | 7a7e0eae5c4d9f89 |
| app/kernel.sh | modified | 169766828fee1813 |
| app/docket-proto/src/client.rs | modified | a39989def4061942 |
| voice-rd/runtime/src/engines.rs | modified | 4b6891a758a56d05 |
| voice-rd/runtime/src/kernel.rs | new | d5305d4d0c37b9e0 |
| voice-rd/runtime/src/main.rs | modified | 386da11afd21ad57 |
| voice-rd/runtime/src/pipeline.rs | modified | 15f6d7943cfab3d5 |
| voice-rd/tools/interrupt_eval.py | new | 0f5c7771a641b3a8 |
| voice-rd/tools/speech_compose.py | modified | 82bbe81e2959be36 |
| voice-rd/tools/speech_norm.py | modified | a1c003c1862af098 |
| voice-rd/tools/stub_kernel.py | new | 049c68910fb533ab |

## Configuration manifest

- branch: feat/pdf-table-recovery; HEAD d030b20; nothing committed
- document engine settings: research/final-semantic-checkpoint-2026-12-17/experimental-settings.json (sha256 d3305d5ff09be262)
- kernel: DOCKET_KERNEL=on, set only by app/kernel.sh; off by default in docketd
- planner and document model: qwen3:14b through local Ollama; embeddings qwen3-embedding:0.6b
- speech: whisper.cpp ggml-large-v3-turbo-q5_0 (GPU); Supertonic F1 default, Pocket TTS optional; wake phrase on; barge-in off
- rustc 1.98.1 (48a229cea 2026-09-01); cargo 1.98.1 (797e8a9bc 2026-08-05); ollama version is 0.32.15
- not to be staged: voice-rd/models, voice-rd/.venv*, voice-rd/**/target, '#/' (a stray database folder dated 2026-12-05 at the repo root)
