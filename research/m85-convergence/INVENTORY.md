# M8.5: inventory

Uncommitted, relative to `c3584e4`.

```
 app/docketd/src/kernel/capabilities.rs           |   3 +
 app/docketd/src/kernel/cognition.rs              |  40 ++++-
 app/docketd/src/kernel/execute.rs                |  26 +++-
 app/docketd/src/kernel/mod.rs                    |   1 +
 app/docketd/src/kernel/taskchat.rs               | 183 ++++++++++++++++++++---
 app/docketd/src/kernel/workflows.rs              | 110 +++++++++-----
 app/docketd/src/kernel/workspace_turn.rs         |   2 +-
 app/docketd/tests/nexus/mod.rs                   |  89 +++++++++++
 backend/src/docket/services/tables/temporal.py   |  11 +-
 backend/tests/unit/ingestion/test_recovery_v2.py |  20 ++-
 10 files changed, 416 insertions(+), 69 deletions(-)

New:
?? app/docketd/src/kernel/alias.rs
?? app/inference/gate.py
?? app/inference/qwen4.sh
?? app/inference/test_gate.py
?? research/m85-convergence/DEPENDENCY_MANIFEST.md
?? research/m85-convergence/ENTITY_RESOLUTION.md
?? research/m85-convergence/FOUNDER_TEST_GUIDE.md
?? research/m85-convergence/FROZEN.txt
?? research/m85-convergence/INTEGRATED_EVALUATION.md
?? research/m85-convergence/INTERRUPTION_RESULTS.md
?? research/m85-convergence/INVENTORY.md
?? research/m85-convergence/PRODUCT_JOURNEYS.md
?? research/m85-convergence/REPORT.md
?? research/m85-convergence/RESOURCE_LEDGER.md
?? research/m85-convergence/RETRIEVAL_RESULTS.md
?? research/m85-convergence/ROOT_CAUSE_MATRIX.md
?? research/m85-convergence/TASK_INTELLIGENCE.md
?? research/m85-convergence/VOICE_RESULTS.md
?? research/m85-convergence/diag.json
?? research/m85-convergence/diag.py
?? research/m85-convergence/eval_audio.json
?? research/m85-convergence/eval_audio.py
?? research/m85-convergence/eval_typed.json
?? research/m85-convergence/eval_typed.py
?? research/m85-convergence/interruption_raw.json
?? research/m85-convergence/journeys.json
?? research/m85-convergence/journeys.py
?? research/m85-convergence/ledger.jsonl
?? research/m85-convergence/release.json
?? research/m85-convergence/release.py
?? research/m85-convergence/run.py
?? research/m85-convergence/stress.json
?? research/m85-convergence/stress.py
```

Do not commit: the linked `.venv*`, `voice-rd/build`, `voice-rd/models`, `research/external-tech-eval/.venv`, `backend/.venv`. A commit would need an explicit path list.

The original `Local_Agent` tree is unchanged (3,256 files match their pre-M8.5 hashes, HEAD `d030b20`, stash untouched).
