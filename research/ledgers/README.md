# Generation ledgers

One line is appended **before** every local-model generation is sent (`tooling/alpha/ledger.py` for Python, the same format from the Rust kernel and voice runtime). `ALPHA_GEN_CAP` refuses further calls once the file holds that many lines, so a cap always applies to **one named file**.

| File | Role |
|---|---|
| `docket-generations.jsonl` | **Canonical.** Default for any run that names no ledger (since 2026-12-21). Experiments cap against this file or name their own with `ALPHA_GEN_LOG`. Never truncated or rewritten. |
| `../inference-ledger.jsonl` | **Historical** (168 lines, Local_Agent era, last line n=168). Preserved as it was, ignored by Git, never written by new runs. The original is also in the `Local_Agent` checkout and the WP-0 backup. |

2026-12-21 entries: lines 1-6 are Activity 1 (integrated runtime verification, cap 6); later lines belong to the diagnostic experiment (cumulative cap 22 across both).

Embedding calls, model loads with no prompt, and calls a sender has already counted (`X-Docket-Counted`) are not generations.

## 26 December 2026, lines 1053 to 1152
`scripts/qa/model_compare.py` wrote one line per request and the project's HTTP guard wrote a second one for the same
request, so these 100 lines are **50 requests** (Ollama's own log agrees). The lines are kept as written. The script now
marks its requests as counted.
