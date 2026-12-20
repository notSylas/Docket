# Modified and new source, M8 working tree over d030b20

The tree also holds uncommitted work from earlier milestones (M1 to M7); this lists what M8 added or edited in the product.

## New (M8)
- app/docketd/src/kernel/clarify.rs (135 lines)
- app/docketd/src/kernel/work.rs (289 lines)
- app/docketd/src/kernel/gate.rs (156 lines)
- app/docketd/src/kernel/supervisor.rs (604 lines)
- app/docketd/src/kernel/workflows.rs (727 lines)
- app/docketd/src/kernel/taskchat.rs (302 lines)
- app/docketd/tests/nexus/mod.rs (345 lines)
- app/docket-app/src/ui/tasks.rs (224 lines)
- app/docket-app/src/ui/tasks_tests.rs (112 lines)
- research/m8-nexus/ (harnesses, results, checkpoints)

## Edited (M8)
- app/docketd/src/kernel/mod.rs
- app/docketd/src/kernel/cognition.rs
- app/docketd/src/kernel/store.rs
- app/docketd/src/kernel/workspace_turn.rs
- app/docketd/src/kernel/web.rs
- app/docketd/src/kernel/execute.rs
- app/docketd/src/kernel/capabilities.rs
- app/docketd/tests/kernel.rs
- app/docket-app/src/kernel_client.rs
- app/docket-app/src/backend.rs
- app/docket-app/src/shell.rs
- app/docket-app/src/ui.rs
- app/docket-app/src/ui/script.rs
- voice-rd/runtime/src/engines.rs
- voice-rd/runtime/src/kernel.rs

## All tracked files differing from HEAD
```
 app/Cargo.lock                                | 137 +++++
 app/docket-app/Cargo.toml                     |   1 +
 app/docket-app/src/backend.rs                 | 187 +++++-
 app/docket-app/src/main.rs                    |   3 +
 app/docket-app/src/shell.rs                   |  39 +-
 app/docket-app/src/ui.rs                      | 819 +++++++++++++++++++++++++-
 app/docket-app/src/ui/acceptance_tests.rs     |  22 +
 app/docket-app/src/ui/documents.rs            |  99 ++++
 app/docket-app/src/ui/inspector.rs            |   3 +-
 app/docket-proto/src/client.rs                |   9 +-
 app/docketd/Cargo.toml                        |   3 +
 app/docketd/src/api.rs                        | 117 +++-
 app/docketd/src/lib.rs                        |  17 +-
 app/docketd/src/tasks.rs                      |  16 +
 backend/src/docket/infra/evidence/store.py    |   7 +
 backend/src/docket/interfaces/worker.py       |  71 ++-
 backend/src/docket/prompts/query.py           |   7 +
 backend/src/docket/services/query/adaptive.py |   8 +
 backend/src/docket/services/query/service.py  |  50 +-
 backend/src/docket/services/tables/query.py   |   3 +
 backend/tests/conftest.py                     |  15 +
 backend/tests/unit/test_evidence_get.py       |   3 +-
 backend/tests/unit/test_unified_engine.py     |   5 +-
 evals/dqc2/oracle_controls.py                 |   2 +-
 24 files changed, 1601 insertions(+), 42 deletions(-)
```
