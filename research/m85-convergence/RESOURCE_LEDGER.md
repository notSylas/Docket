# M8.5: resources

## Generations (`ledger.jsonl`, written by the shared provider before each request is sent)

| Category | Approved | Used |
|---|---|---|
| diagnostics | 20 | 15 |
| development | 28 | 21 |
| typed | 36 | 28 |
| voice | 24 | 8 |
| contingency | 12 | 0 |
| Total | 120 | 72 |

Of these: 7 failed (7 in development because the journey script ran with the model server stopped), 3 cancelled on purpose.
Cumulative: 998 + 72 = 1070, ceiling 1,187. The 22 reserved for Gmail and the 47 older unused were not touched.

## Machine

AMD GPU, 16 GB. With Qwen4 loaded (`--fit-target 4300`) about 12.5 GiB of GPU memory was in use; with the embedding model also loaded, about 15.3 GiB. A peak during speech, embeddings, documents, browser and queued tasks together was **not** sampled in M8.5; M8 recorded 15,768 of 16,304 MiB.

No downloads, installs, system configuration, driver or swap changes.
