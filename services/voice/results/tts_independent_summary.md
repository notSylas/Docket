| run | load s | 1st call first-audio ms | warm first-audio ms p50 | p95 | RTF p50 | RTF p95 | CPU cores avg | peak RSS MB | cancel ms | n | skipped |
|---|---|---|---|---|---|---|---|---|---|---|---|
| kokoro_model_af_heart | 0.34 | 324 | 612 | 2087 | 0.080 | 0.130 | 7.79 | 1458 | 1605.1 | 64 | 0 |
| kokoro_model_am_michael | 0.32 | 380 | 706 | 2295 | 0.082 | 0.128 | 7.79 | 1485 | 1751.5 | 64 | 0 |
| kokoro_model_quantized_af_heart | 0.21 | 320 | 615 | 2390 | 0.081 | 0.144 | 7.83 | 1244 | 1821.5 | 64 | 0 |
| kokoro_model_quantized_am_michael | 0.21 | 383 | 735 | 2651 | 0.084 | 0.120 | 7.85 | 1263 | 1993.5 | 64 | 0 |
| pocketpy_english_18m_2026-10_marius | 1.36 | 27 | 25 | 28 | 0.055 | 0.058 | 1.80 | 797 | 16.3 | 64 | 0 |
| pocketpy_english_2026-10_marius | 1.57 | 73 | 83 | 98 | 0.167 | 0.170 | 1.65 | 1088 | 14.1 | 64 | 0 |
| pocketpy_english_2m_2026-10_marius | 1.35 | 13 | 9 | 11 | 0.024 | 0.027 | 1.72 | 666 | 5.2 | 64 | 0 |
| pocketpy_english_7m_2026-10_marius | 1.35 | 20 | 16 | 20 | 0.037 | 0.039 | 1.65 | 937 | 21.5 | 64 | 0 |
| qwen_0.6B_Ryan | 2.55 | 9038 | 21718 | 39634 | 2.766 | 2.812 | 7.95 | 5752 | 43575.0 | 16 | 0 |
