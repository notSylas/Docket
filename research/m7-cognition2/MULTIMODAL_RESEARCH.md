# Image input: feasibility only

Qwen4 with its BF16 projector on llama.cpp (`--fit-target 2500`), three images made here (`multimodal/probe.py`); no
host screen was captured and nothing controls mouse or keyboard.

| Image | Question | Result | s |
|---|---|---|---|
| Bar chart I drew | best day and value | correct | 1.3 |
| Invoice-like text I drew | total and due date | correct | 1.4 |
| This app's own window, rendered from test data | what waits for approval, which buttons | correct | 2.2 |

GPU memory 15.9 GB without embedding or speech. Three clean, large-print images say the path works, nothing about
accuracy on scans, photographs, dense tables or hostile text in images. It is not wired into the product.
