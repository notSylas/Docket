LLM alone: 51.5 tok/s, VRAM used 11041-11073 MB

| workload (with qwen3:14b generating) | LLM tok/s p50 | LLM change | VRAM max MB | first-audio ms p50 | p95 | RTF p50 | RTF p95 | n |
|---|---|---|---|---|---|---|---|---|
| kokoro_fp32_af_heart | 51.0 | -0.9% | 11089 | 638 | 1971 | 0.086 | 0.119 | 32 |
| kokoro_q_af_heart | 51.0 | -0.9% | 11115 | 638 | 2021 | 0.087 | 0.114 | 32 |
| pocketpy_18m | 51.2 | -0.5% | 11116 | 26 | 30 | 0.053 | 0.064 | 48 |
| pocketpy_2m | 51.3 | -0.3% | 11139 | 10 | 12 | 0.029 | 0.031 | 48 |
| pocketpy_default | 51.1 | -0.7% | 11123 | 87 | 103 | 0.175 | 0.181 | 48 |
| qwen_subset | 51.1 | -0.7% | 11160 | 13711 | 20282 | 2.888 | 2.915 | 2 |
| rust_18m | 51.2 | -0.6% | 11084 | 9 | 12 | 0.021 | 0.025 | 48 |
| rust_default | 50.8 | -1.4% | 11118 | 36 | 41 | 0.085 | 0.096 | 48 |
| whisper_small_en | 50.9 | -1.2% | 11137 | whisper final p50 746 (p95 1218) | - | RT 0.115 | - | 33 |
