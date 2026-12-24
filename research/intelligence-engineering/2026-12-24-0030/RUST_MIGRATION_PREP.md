# Q10: Rust migration preparation (no migration performed)

Scope of this task: inventory, typed contracts, executable parity harness, migration order. No product code was changed and nothing was ported. Everything below was read from `services/document-worker/src/docket/services/**` and `crates/**` at branch `recovery/intelligence-2026-12-24`. Migration remains gated on the intelligence qualification (Q11) and a product baseline; this document does not start it.

## 1. Inventory of the Python modules that matter for the verified pipeline

Paths are under `services/document-worker/src/docket/services/`. "Boundary" is what the module touches other than its arguments.

| Module | LOC | Imports from docket | Pure or IO | Notes for a port |
|---|---|---|---|---|
| `query/derivation.py` | 361 | `citation_audit.figures` (lazy, cyclic) | Pure (stdlib `re`, `decimal`, `itertools`) | `Decimal` arithmetic, subset-sum search over at most 10 operands, rounding modes. Needs an exact decimal type in Rust. |
| `query/verification.py` | 299 | `services.query` | Pure | Selection checks (extremum, ambiguous referent, cell_unbound, unit_mismatch) over markdown tables in passages. |
| `query/citation_audit.py` | 713 | `binding`, `conflict`, `derivation`, `direction`, `hardening`, `injection`, `verification`, `citations` | Pure; inputs are duck-typed passages (`chunk_id`, `evidence_version_id`, `text`, `citation_label`); optional `trace` sink | The orchestrator of the audit. Defines 16 violation codes (18 with the 2 from `direction`). Highest fan-in. |
| `query/enforcement.py` | 117 | `citation_audit`, `direction`, `citations`, `table_rows.is_guard_answer` (lazy) | Pure | `withhold(answer, record, question)`; fail-closed (any exception becomes a withdrawal). |
| `query/direction.py` | 311 | `citation_audit`, `citations` | Pure except `version_roles(session_factory, cited)` (SQLAlchemy read) | Split: `check` is pure, `version_roles` is a DB lookup that should stay behind a storage trait. |
| `tables/period_scope.py` | 513 | `periods`, `plan`, `units` | Pure (works on table dicts) | Calendar and fiscal resolution; 38 lookaround assertions in its regexes. |
| `tables/engine.py` | 1188 | SQLAlchemy, content store, structure reader, resolver, authorization, `plan`, `units`, `periods`, `temporal` | IO heavy (DB, content-addressed store, authorization re-check) | The execution core is pure arithmetic over a table dict, but it is welded to loading. Needs an internal split before any port. |
| `tables/plan.py` | 269 | `errors` | Pure (pydantic, strict, frozen) | 9 closed operations, no expression language. The schema is the contract. |
| `tables/plan_schema.py` | 138 | `plan` | Pure | Compiles the plan schema for constrained decoding; derived, not authored. |
| `tables/units.py` | 669 | `workbook_reader`, `table_context`, `parsing.values`, `errors` | Mostly pure; two infra imports to check | Cell parsing, units, accounting parentheses, date reading. |
| `tables/combine.py`, `compose.py`, `bound.py`, `bindings.py`, `integrity.py`, `adjust.py`, `totals.py`, `scope.py`, `rounding.py` | 341, 280, 305, 453, 477, 578, 133, 260, 61 | engine, units, question | Mixed | Multi-table combine, revision overlay, page-integrity checks. Port after the engine split. |
| `tables/agreement.py` | 129 | `errors`, `plan`, `units` | Pure | Whether the plan matches the family the question asked (change, ratio, share, gap). |
| `tables/completeness.py` / `query/completeness.py` | 111 / 407 | `units` / `citations` | Pure | Unmet-requirement detection. |
| `query/reattribution.py` | 106 | `citation_audit`, `citations` | Pure | Moves a citation to the passage that prints the figure. |
| `query/range_clause.py` | 120 | none | Pure (stdlib) | "Grade 7" style scope clauses. |
| `query/injection.py` | 451 | `services.query` | Pure | 52 compiled patterns; sentence-level quarantine and `sanitize`. |
| `query/hardening.py` | 408 | none | Pure (stdlib, unicodedata) | Invisible-character stripping, number words, channel rendering. |
| `outcome.py` | 106 | `table_rows` | Pure | The 8-value `AnswerOutcome` enum and fallback rules. |
| `tables/errors.py` | 34 | none | Pure | Closed refusal codes: `LIMITATIONS` (16) and `FALLBACKS` (11). |

The modules listed above (excluding `tables/candidates.py` and `tables/question.py`, which are retrieval and planning) total about 9,300 lines of Python. Roughly 3,100 lines (derivation, verification, citation_audit, enforcement, direction check, period_scope, agreement, range_clause, outcome, errors, plan) are pure and have no storage dependency.

Port-relevant measurements (regex counts from the source): `injection` 52 compiled patterns and 19 lookarounds, `hardening` 35 and 19, `citation_audit` 14 and 15, `period_scope` 23 and 38, `units` 18 and 15. Rust's `regex` crate has no lookaround or backreferences, so a port needs `fancy-regex` or hand-written scanners. This is the main non-obvious cost and the main parity risk (match offsets and Unicode word-boundary semantics differ between engines).

## 2. Existing Rust counterparts

`crates/docketd/Cargo.toml` and `crates/docket-proto/Cargo.toml` depend only on `serde` and `serde_json`: there is no `regex`, no decimal crate, and no Unicode normalisation crate yet.

| Rust file | LOC | What it already does | Python counterpart | Gap |
|---|---|---|---|---|
| `kernel/envelope.rs` | 261 | Follow-up evidence resolution against current scope, drop reasons, turn outcome derivation; pure over store records | `outcome.py` (partly), none for scope | `AnswerOutcome` enum exists in `docket-proto/src/turn.rs` with the same 8 values. |
| `kernel/compare.rs` | 505 | Difference and change over two typed figures, same measure/entity/unit, one differing axis, direction never silent | The follow-up arithmetic that Python leaves to the model path | Uses its own figure parser (`provenance.rs::figures`), not `derivation.occurrences`. |
| `kernel/followup.rs` | 758 | Deictic period ("in that quarter"), follow-up detection | Question-side only | No Python equivalent to diff against; covered by `crates/docketd/tests/followup`. |
| `kernel/provenance.rs`, `store.rs` | 209, 504 | `Value {number, unit}`, `Fact {question, value, versions, cites}` | The `Fact` of the typed contract below | Number is a string; unit set is INR/USD/EUR/GBP/percent only (Python knows 14 currency codes and scale words). |

No Rust code exists for: figure derivation, citation audit, enforcement, direction and role checks, period scope, table execution, injection screens. Those are the whole of the verified pipeline, so the migration is mostly greenfield on the Rust side.

## 3. Typed contracts (language-neutral JSON Schema)

Written into `parity/schemas/` (draft 2020-12) by `parity/gen_schemas.py`:

| Schema | Source structure | How it is derived |
|---|---|---|
| `plan.schema.json` | `tables/plan.py` (`Lookup, Select, Aggregate, RowAggregate, Count, Pairwise, GroupBy, ColumnsSum, ExtremumLookup`) | Generated from the live pydantic `TypeAdapter`, so it cannot drift. |
| `fact.schema.json`, `citation.schema.json` | `kernel/store.rs::Fact`, `provenance.rs::Value`, `query/citations.py` | Transcribed from the Rust structs and the citation tag format. |
| `evidence.schema.json` | `infra/retrieval/resolver.py::ResolvedEvidence` | Field-for-field. |
| `derived_result.schema.json` | `query/derivation.py::Derivation.record()` | Field-for-field; decimals are strings printed without exponent. |
| `operation_result.schema.json` | `tables/engine.py::OperationResult` (identity-free projection) | The projection the goldens use: no row or chunk ids, which are random per ingestion. |
| `violation.schema.json`, `audit_record.schema.json` | `citation_audit._violation`, `audit()` return | Closed `code` enum read from the live constants (18 codes: 16 in `citation_audit` plus the 2 in `direction.CODES`). |
| `withheld.schema.json` | `enforcement.Withheld` | `null` means nothing withheld. |
| `refusal.schema.json` | `tables/errors.py` | Closed code set from `LIMITATIONS | FALLBACKS`. |
| `answer_outcome.schema.json` | `outcome.py` | 8 values, equal to the Rust enum. |
| `period_spec.schema.json` | `period_scope.Spec` | Field-for-field. |

`gen_schemas.py` also validates every golden instance against these schemas (70 instances, 0 invalid at commit time). Contract decisions a port must keep: numbers are decimal strings, never floats; sets are emitted as sorted arrays; unknown fields are rejected on plans (`extra="forbid"`, `strict`, `frozen`).

Known contract looseness (to fix when the contract is frozen, not now): the `operation` set of `derived_result` is open in Python; `operation_result.operands[].role` has a fifth value `ranked` not mentioned in the engine docstring; the violation `detail` is free text and the figure list is only present on direction findings.

## 4. Parity harness (executable, committed)

Location: `research/intelligence-engineering/2026-12-24-0030/parity/`. See `parity/README.md`.

- `dump_golden.py` calls the existing Python functions on invented fixtures and writes `golden/<suite>.json` (input plus expected output). `--check` recomputes and diffs against the committed goldens; it was run twice and reproduces byte for byte.
- Suites and case counts: `derivation` 13, `period_scope` 28, `direction_role` 8, `enforcement` 8, `screens_outcome` 24 (injection sanitize, hardening, range clause, agreement family, outcome helpers), `citation_audit` 5 (end-to-end audit), `table_operations` 18 (real ingestion of tiny CSVs, then `extremum_lookup`, lookup, sum, max, average, count, difference, compare, group, filter-in, plus refusals: tie, missing value, unknown column, label column, no matching row, invalid plan).
- The table suite runs production ingestion into a scratch temp directory (Docling parser, SQLite, content store) because the engine cannot be called without it. It uses a fake inference gateway and the offline token counter, makes no model call and no network call, and never resolves the real data directory. Non-deterministic identifiers (row ids, chunk tag hashes) are normalised so goldens are stable.
- Coverage limits: these are characterisation goldens, not a proof of correctness. 18 table cases and 5 audit cases are a thin slice; the audit goldens include behaviour a reviewer might consider wrong (for example the `uncited` case yields no violation because the audit judges figures, and `agreement.asked_family` returns null for some change questions). They pin current behaviour so a port is diffed against it; they do not endorse it. Mutation of cases belongs to the port phase.

How a Rust port consumes it: read each `golden/*.json`, deserialize `input`, call the Rust function, compare to `expected` after the same normalisation (decimal strings, sorted sets, null for none).

## 5. Migration order, risk and rollback

Each step ends with: goldens green, the Python unit tests for the area green, and a requalification run authorised separately (see Q11). Python stays the production path until a step passes. The switch is a runtime flag per capability, default off, so rollback is turning the flag off; no data migration is involved in steps 1 to 3.

| # | Step | Content | Risk | Rollback |
|---|---|---|---|---|
| 1 | Typed contracts | Freeze the schemas, generate Rust types (serde) and Python models from them, add a contract test that round-trips goldens. | Low. Schema drift if the Python record shape changes silently. | Delete the generated crate; nothing consumes it. |
| 2 | Deterministic execution | Split `engine.py` into loading (stays Python) and a pure `execute(plan, table) -> OperationResult` core; port the core, `units`, `period_scope`, `agreement`, `rounding`, `totals`. Needs a decimal crate and a lookaround-capable regex strategy. | Medium-high. Unit and header parsing is regex-heavy; fiscal/period resolution has 38 lookarounds; accounting parentheses and negative zero are classic divergences. Provenance per operand must be preserved. | Flag off; Python `TableEngine` unchanged. |
| 3 | Authoritative verification | Port `derivation`, `citation_audit`, `direction.check`, `enforcement`, `verification`, `reattribution`, `range_clause`, `completeness`. | High. This is the part that prevents confident wrong answers; a port that is more permissive silently lowers safety, and `enforcement` is fail-closed by design. Subset-sum search ordering must match to give identical derivations. | Flag off; run both and fail closed on any disagreement during shadow mode. |
| 4 | Knowledge infrastructure | Content-addressed store reads, structure reader, authorization re-check, `version_roles`. | High: authorization and integrity. Touches SQLite schema owned by Alembic. | Flag off; read-only first, never write. |
| 5 | Retrieval | FTS/vector retrieval, candidate ranking, `table candidates` (1,698 lines). | Medium. Quality, not safety, but ranking ties and tokenisation affect recall. | Flag off. |
| 6 | Semantic planning | Intent and plan production (model-facing, grammar constrained by `plan.schema.json`). | Medium. Depends on the model client; limited by generation allowance for any requalification. | Flag off. |
| 7 | Remaining orchestration | Query service glue, adaptive routing, answer composition. | Medium. Largest surface, least pure. | Flag off. |

Injection and hardening screens (`injection.py`, `hardening.py`, 859 lines, 38 lookarounds) are security-relevant and pure: port them with step 3, not later, so that the Rust verification never receives unscreened text. Python remains for specialised capabilities (document parsing via Docling, OCR, embeddings), as decided.

Preconditions before step 1 starts: the Q11 qualification outcome exists; the product baseline is recorded; the variance finding (see `QUALIFICATION_HANDOFF.md`) is understood, because a port must be qualified against a distribution, not one run.

## 6. Does Apache DataFusion address an actual requirement?

No, not on the evidence in the code.

- The table engine is deliberately a closed set of 9 operations over one table (`plan.py` docstring: "no expression, formula, code or query language"). Nothing in the pipeline needs a SQL planner or optimiser.
- Scale is small: `MAX_OPERATION_ROWS = 10_000` (the engine refuses larger tables with `too_large`), and the PDF page checks are capped at 2,000 rows. Operations are single-pass scans over at most ten thousand rows.
- What the engine must deliver is not what a columnar engine offers: per-operand cell identity (row id, column id, original printed text, unit, locator, chunk ids), refusal semantics (tie, missing value, total-row exclusion, unit incompatibility, unverified revision), and exact decimal arithmetic with a stated rounding. DataFusion would return a result set without cell provenance and would use Decimal128 (38 digits) or floats, not arbitrary-precision decimals; every one of the semantic rules above would still be hand-written around it.
- Cost is large for no gain: a very large dependency tree, Arrow schema mapping for tables whose columns are heterogeneous text, and a new behaviour surface that would need its own requalification.
- Revisit only if a concrete requirement appears: tables beyond roughly a million rows, SQL over files as a user feature, or joins across many large sources. None exists in the inventory above.

## 7. Open items

- The `engine.py` loading/execution split (step 2) is a Python refactor and is itself a behaviour-risking change; it needs the goldens and the 37 existing extremum tests as a safety net.
- Rust decimal and regex crate choices are undecided (candidates: `rust_decimal` or `bigdecimal`; `fancy-regex`). Pick with a spike that runs `golden/derivation.json` and `golden/period_scope.json`.
- The Rust `Value.unit` set (5 units) is narrower than Python's currency and scale handling; unify when the contract is frozen.
