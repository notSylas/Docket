# docket-core

The Rust intelligence core: typed contracts, exact decimal execution with semantic checks, derivation and citation
verification, and the claim binding policy. Pure code; no model, storage or network.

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
| Arithmetic of table operations and multi-part combinations | Rust when `rust`; Python seam `intelligence/tables/executor.py` |
| Operand checks: authorized version, entity, measure, period, unit, scale, total lines, evidence of the same version | Rust checks; Python (`tables/semantics.py`) reads each operand's properties and what the plan and question require |
| Whether a figure written in prose recomputes (search, rounding, unit agreement) | Rust when `rust`; Python reads the numbers, unit words, cued operations, written equations and day counts from text |
| Which passages an answer cites, unknown tags, one entry per passage | Rust when `rust` (`citations.rs`); Python seam `query/citations.py` |
| Row and column selection, unit reading, plan validation, period and entity binding, day counts | Python |
| Planner, retrieval, prose verification, citation audit, publication gate, ingestion, OCR | Python |
| Lifecycle, tasks, conversation, approvals, follow-up comparisons | Rust (`docketd`) |

In `rust` mode an unavailable core refuses a calculation, verifies no derivation and counts no citation.

## Figures from PDF, DOCX and formatted spreadsheets
`docket-knowledge` reads each such table against its file (`reading.rs`, `pdf_check.rs`, `unit_notes.rs`) and hands the
planner a `FileReading`: a refusal, or every figure with its unit. CSV files and plain workbooks are read from the printed
cells as before. PDF tables need PDFium (`DOCKET_PDFIUM_LIB`, else the copy `pypdfium2` ships in the installed or worker
environment); without it they are refused. Check: `DOCKET_TEST_PYTHON=... cargo test -p docket-knowledge --test format_tables`.

## Contracts
`contract.rs`: `DocumentRef`, `EvidenceRef`, `SemanticFact`, `ExecutionRequest` (operation, `BoundOperand`s with their evidence,
`Constraints`), `VerifiedResult`, `Refusal`. `derive.rs` and `citations.rs` define the two verification requests
(`"task": "derive"`, `"task": "citations"`). Decimals are strings. Requests reject unknown fields.

## Checks
`cargo test -p docket-core`; `pytest tests/unit/test_rust_execution.py tests/unit/test_rust_verification.py`;
`scripts/qa/rust/e2e.py` (a question through the running daemon, scripted model); `scripts/qa/rust/timing.py`.

Cost, one release build on the development machine (median): the core is slower than Python for every case measured,
because of JSON and the pipe: sum of 3 values 74 us against 2; sum of 2,000 values 10 ms against 0.45 ms; one derivation over
8 operands 2.3 ms against 2.0 ms; citations over 20 passages 70 us against 4. The move is for one checked implementation,
not speed.

## Migration checklist
- [x] Typed contracts
- [x] Exact decimal execution with semantic checks
- [x] Python/Rust parity and the three routing modes
- [x] Entity, measure, period and evidence per operand, filled by the engine
- [x] Derivation arithmetic and citation validation
- [ ] Claim binding policy (`verify.rs`): library only, not yet used by the answer path
- [ ] Move the kernel calculator and follow-up comparison onto this crate's decimal
- [ ] Route display rounding (`tables/rounding.py`) through the executor
- [ ] Verification: citation audit and enforcement, then knowledge storage, retrieval, planning
