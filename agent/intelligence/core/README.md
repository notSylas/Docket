# docket-core

The Rust intelligence core: typed contracts, exact decimal execution, and the claim binding policy. Pure code; no model, storage or network.

## Routing
`rust_execution` (`config/kernel-settings.json`, or `DOCKET_RUST_EXECUTION` for a worker run by hand):

| Mode | Who computes | On disagreement or failure |
|---|---|---|
| `python` (default) | Python engine; no request is built | unchanged behaviour |
| `shadow` | both, same bound operands | Python result used; `rust_execution` record on the result, warning in the worker log |
| `rust` | `docketd execute` only | a Rust refusal, or an unavailable core, refuses. Python is never a fallback |

Rollback: set `python` and restart. No data changes in any mode.

## Ownership now
| Area | Owner |
|---|---|
| Arithmetic of table operations (sum, average, min, max, count, group, argmin, argmax, difference, compare) and multi-part combinations (difference, sum, percent change, ratio, share) | Rust when `rust`; Python seam `intelligence/tables/executor.py` |
| Row and column selection, unit reading, plan validation, period and entity binding | Python (`intelligence/tables`) |
| Planner, retrieval, prose verification, citation audit, publication gate, ingestion, OCR | Python |
| Lifecycle, tasks, conversation, approvals, follow-up comparisons (`kernel/compare.rs`, `kernel/tools.rs` calculator) | Rust (`docketd`) |

## Contracts
`contract.rs`: `DocumentRef`, `EvidenceRef`, `SemanticFact`, `ExecutionRequest` (operation, `BoundOperand`s, `Constraints`), `VerifiedResult`, `Refusal`. Decimals are strings. Requests reject unknown fields.

## Migration checklist
- [x] Typed contracts
- [x] Exact decimal execution with semantic checks
- [x] Python/Rust parity and the three routing modes
- [x] Claim binding policy (`verify.rs`): library only, not yet used by the answer path
- [ ] Pass entity, measure and period per operand from the Python binder (the checks exist; the engine does not fill them yet)
- [ ] Move the kernel calculator and follow-up comparison onto this crate's decimal
- [ ] Port `query/derivation.py` (prose figure derivation) against its golden vectors
- [ ] Route display rounding (`tables/rounding.py`) through the executor
- [ ] Verification: citation audit and enforcement, then knowledge storage, retrieval, planning
