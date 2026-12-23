# Task queue (source of truth: TASK_QUEUE.json; deadline 2026-12-25 00:30 IST)
Rule: P0/P1 before P2/P3; blocked tasks never stop independent work; no new generations beyond MISSION.md allowances; no push.

| ID | Pri | Status | Depends | Title | Next |
|---|---|---|---|---|---|
| Q0 | P0 | RUNNING | - | Complete 16h intelligence mission (phases A-G) | await P1-B, then freeze + 43-item regression |
| Q1 | P0 | RUNNING | Q0 | Intelligence regression closure (confident-wrong, false rejections, binding, authz) | - |
| Q2 | P1 | QUEUED | Q1 | Generalized reasoning architecture (typed plan/evidence/execution/verification, fewer LLM duties) | - |
| Q3 | P2 | QUEUED | Q1 | Native Docling qualification | - |
| Q4 | P2 | QUEUED | Q1 | Performance optimisation (generations, prompt size, tails, RAM/VRAM, cleanup) | - |
| Q5 | P3 | QUEUED | - | Native Linux computer control (AT-SPI), default off | - |
| Q6 | P3 | QUEUED | - | KIVON voice integration; human acceptance tests prepared | - |
| Q7 | P3 | QUEUED | - | Obscura read-only browser readiness measurements | - |
| Q8 | P3 | QUEUED | Q1 | Renaissance desktop closure vs production runtime | - |
| Q9 | P3 | QUEUED | Q8 | Portable Linux preview package; fix orphaned daemon/worker | - |
| Q10 | P2 | QUEUED | Q2 | Rust migration preparation (inventory, contracts, parity tests, order, rollback) | - |
| Q11 | P1 | QUEUED | Q1,Q2 | Fresh independent qualification preparation (frozen candidate + handoff only) | - |
| Q12 | P3 | BLOCKED | Q11 | Incremental Rust-native migration | - |

Acceptance criteria per task are in the JSON file.
