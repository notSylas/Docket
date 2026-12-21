# Inventory

## Code (all uncommitted, over `d030b20`)
New: `app/docketd/src/kernel/{fsafe,workspace,workspace_turn,apps}.rs`, `app/testapps/{viewer,table}.py`.
Changed since the M6.5 checkpoint: `app/docketd/src/kernel/{mod,tools,actions,execute,cognition,mail}.rs`,
`app/docketd/tests/kernel.rs`, `app/kernel.sh`, `app/docket-app/src/{kernel_client,backend,ui,ui/script,ui/acceptance_tests}.rs`,
`voice-rd/runtime/src/speech_plan.rs`, `voice-rd/tools/{stub_kernel,interrupt_eval}.py`.
All new capability is behind flags that are off by default.

## Research (`research/m7-cognition2/`)
Documents (this folder); `eval/` cases, frozen inputs, hashes, raw replies and resource samples; `speed.py/.json`;
`voice_e2e.py`, `voice-qwen4.json`; `multimodal/`; `screenshots/`; `gate.py` (counting proxy), `ledger.jsonl`,
`llama.sh`, `qwen4.sh`, `mag_probe.py`; `checkpoint/`.

## Outside the repository
| Path | What |
|---|---|
| `~/docket-m7-models/` | Qwen4 model, n-gram table, projector (38.2 GB) |
| `~/docket-m7-llama/bin/` | llama.cpp build |
| `~/docket-m7-magnitude/` | Magnitude release, engine, isolated home |
| session scratch `.../scratchpad/m7/` | source clones (llama.cpp, Magnitude), scratch libraries, logs. Can vanish on reboot |

## Model digests
Ollama: qwen3.5:9b-q4_K_M `56671c2ab938`, gpt-oss:20b `f38aa0c53da5`, qwen3-embedding:0.6b `ac6da0dfba84`. None deleted.

## Noticed, not mine
An untracked folder `#/` at the repository root (a database and stores dated 2026-12-05). Left untouched and not in the
checkpoint.
