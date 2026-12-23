# Rust orchestration (Goose / oi-kit) and compute (DataFusion): source-level catalog

Date 2026-12-23. Evaluate-only. No external code was built or run; reading and Cargo.toml/Cargo.lock inspection only.
Clones (shallow, depth 1) under `/tmp/claude-1000/s/245365216758/scratchpad/refs/{goose,datafusion}`.
Hard constraints honoured: no second router, no second conversation store, no model-generated SQL.

## 1. Provenance

| | Goose (aaif-goose/goose) | Apache DataFusion |
|---|---|---|
| Commit | 2c15ebd (2026-12-22) | 3f47099 (2026-12-22) |
| Version | workspace 1.64.0; oi-kit crates 0.1.0-alpha.17 | 57.0.0-dev (main) |
| License | Apache-2.0 (`Cargo.toml` workspace license; LICENSE) | Apache-2.0 (LICENSE.txt, NOTICE.txt) |
| MSRV | rust-version 1.95.0 | rust-version 1.95.0 |
| Activity | commit one day old; release-plz, GOVERNANCE.md (AAIF/Linux Foundation) | commit one day old; ASF project, 40 crates |
| Lock-file packages | 1108 (whole workspace incl. app) | 684 (whole workspace incl. cli, benchmarks) |
| Pre-1.0 risk | oi-kit crates are alpha, API will churn | Stable-ish but a breaking major roughly every 1-3 months |

Docket's MSRV/toolchain was not changed or checked here; both references require 1.95, so confirm Docket's `rust-toolchain` first (`/home/pc/Desktop/Rajdeep_Dev/Docket/Cargo.toml`).
Docket daemon deps today are tiny: axum(http1), tokio, ureq(rustls), ring, serde, libc (`crates/docketd/Cargo.toml`). Any adoption below must be weighed against that.

## 2. Goose: what is actually in the tree

Important discovery: Goose has been split into reusable `oi-kit-*` crates (the "oi-kit" check is positive). `crates/goose` (193k lines) is the application layer; the oi-kit crates are the engine.

| Crate | Lines | Role | Key symbols |
|---|---|---|---|
| `oi-kit-provider-types` | 36k | Provider trait, message/conversation types, errors, retry, permission enums | `base.rs: trait Provider` (stream/complete, `MessageStream`), `errors.rs: ProviderError`, `retry.rs: RetryConfig, should_retry, delay_for_attempt`, `permission.rs: Permission, PermissionConfirmation`, `conversation/`, `canonical/` (bundled model registry) |
| `oi-kit-agent` | 21k | Agent loop as a state machine, MCP client, extensions, tool approval, compaction op | `machine.rs: StateMachine, Step, trait EffectHandler`, `operation.rs: trait Operation, OperationResult, RunStatus::Cancelled, Emitter{cancel: CancellationToken}`, `inference.rs`, `tool_approval.rs: trait ToolApproval, ApprovalDecision{Allow,Deny,Ask}`, `mcp/client.rs`, `mcp/stdio.rs`, `mcp/streamable_http.rs`, `extension/registry.rs`, `max_turns.rs`, `unhandled_tool_calls.rs`, `subagent.rs`, `skills/` |
| `oi-kit-context-management` | 1.4k | Conversation compaction | `lib.rs: compact(), CompactionInput/Output, DEFAULT_COMPACTION_THRESHOLD=0.8`, `summarize.rs`, `structured.rs: StructuredSummary` (file activity), minijinja templates |
| `oi-kit-providers` | 19k | Concrete providers | `ollama.rs`, `openai_compatible.rs`, `anthropic.rs`, `google.rs`, `local_inference.rs`, `declarative/` |
| `oi-kit-local-inference` | 10k | In-process llama.cpp (+MLX) | needs `llama-cpp-2` (C++ build, cuda/vulkan/metal features); `tool_emulation.rs`, `native_tool_parsing.rs` |
| `oi-kit-acp`, `goose-acp-*` | 2.7k/3.5k | Agent Client Protocol client and types | external-agent-as-session |
| `goose` | 193k | App: session manager, config, recipes, scheduler, server | `session/session_manager.rs` (SQLite-backed, `legacy.rs`, `session_naming.rs`) |

### Mechanism trace

- **Agent loop**: `oi-kit-agent/src/machine.rs` drives a list of `Operation<S,E>` (inference, compaction, tool approval, MCP tool execution, max-turns, empty-response, steer). Effects (`ConversationEffect`) are applied by a host-supplied `EffectHandler`, so the host owns persistence. This is the cleanest reuse seam in Goose. Source-confirmed.
- **Tool dispatch / MCP**: `mcp/client.rs` (1529 lines, on `rmcp`), stdio and streamable-HTTP transports, `lease.rs`, `tool_schema_normalize.rs` (1068), `tool_unicode_tags.rs` (hidden-unicode-tag injection filter), `malware_check.rs` (1110, checks packages for stdio MCP launches). The security helpers are small, self-contained, and valuable.
- **Providers + Ollama**: `trait Provider` streams `(Option<Message>, Option<ProviderUsage>)`; `ollama.rs` and `local_inference.rs` exist. `ModelConfig`, canonical registry give context limits, which compaction uses.
- **Approval**: `trait ToolApproval::check(session, conversation, requests) -> Vec<ApprovalDecision>`; Allow/Deny/Ask with prompt metadata, `on_confirmation` callback. Modes in `goose_mode.rs`. It is a policy hook, not bound to arguments by digest, not expiring, no separate channel.
- **Compaction**: threshold 0.8 of context window; in-band and standalone modes; recovers from context-length errors (`MAX_CONTEXT_ERROR_COMPACTIONS = 2`); yields a summary message plus a continuation text, replaces conversation via `ReplaceConversation`.
- **Cancellation**: `tokio_util::CancellationToken` through `Emitter`; `finalize_cancellation` in `operation.rs` and `inference.rs` (closes dangling tool requests). Streaming is native (`MessageStream`).
- **Error recovery**: `retry.rs` (transient-only option, backoff), `empty_response.rs`, `unhandled_tool_calls.rs`, `exit_on_error.rs`.
- **Session persistence**: lives in `goose` app crate (SQLite), NOT in oi-kit. The agent crate is persistence-agnostic. Good for us: nothing to reject on "second store" grounds, because we would never adopt `goose::session`.

### Separability and dependency weight

| Candidate | Standalone? | Dep cost | License fit | Verdict |
|---|---|---|---|---|
| `oi-kit-context-management` | Yes (depends only on provider-types) but provider-types drags reqwest, rmcp, zstd, regex, chrono | medium via provider-types | Apache-2.0 ok | ADAPT (take the algorithm and templates; do not take crate) |
| `oi-kit-provider-types` | Self-contained but 36k lines and rmcp coupled to its message model | heavy for our daemon | ok | REJECT as dependency |
| `oi-kit-agent` | Needs provider-types, rmcp, jsonschema, blake3; alpha API | heavy | ok | REJECT as loop; ADAPT pieces |
| `oi-kit-providers` (ollama) | Needs provider-types, reqwest | heavy | ok | REJECT (Docket already has loopback Ollama in `kernel/model.rs`) |
| `oi-kit-local-inference` | llama.cpp C++ build | very heavy | ok | DEFER (conflicts with Ollama-based local-first story and cross-platform packaging) |
| `rmcp` (the MCP SDK Goose uses, upstream of Goose) | Standalone official Rust SDK | medium | Apache-2.0 | INTEGRATE later, behind our permission layer (not Goose-owned) |
| `mcp/tool_unicode_tags.rs`, `mcp/tool_schema_normalize.rs` | Pure functions over JSON | tiny | ok | ADAPT (copy-with-attribution or reimplement; ~1.5k lines incl. tests) |
| `mcp/malware_check.rs` | Network lookup to OSV-style service | small | ok | DEFER (only relevant once we launch third-party MCP servers; also conflicts with offline-first unless optional) |

## 3. Docket kernel vs Goose (read: `crates/docketd/src/kernel/*`, 18.5k lines)

| Concern | Docket | Goose / oi-kit | Net |
|---|---|---|---|
| Model access | `model.rs: Model` single loopback Ollama call, generation counter with flock cap (`reserve`), `ModelError{Budget,Cancelled,Timeout,Failed}`; returns text only, cannot dispatch tools | `trait Provider` multi-provider streaming + tools | Docket deliberately narrower. No provider trait for models: gap, but intentional. A thin local `ModelProvider` trait (Ollama, OpenAI-compatible endpoint, later remote) is a Docket-native job; Goose's `Provider` is the design reference only |
| Permissions | `tools.rs: Effect, ToolSpec, permitted, validate`, closed registry; `approval.rs: digest(tool,version,principal,account,resource,args,precondition)`, SHA-256 bound, TTL 120 s, single-use, `Approval::consume`, only local control can grant; `actions.rs` commit points and cancellation semantics per action | `ToolApproval` Allow/Deny/Ask hook; permission mode | Docket clearly stronger. Nothing to adopt |
| Cancellation | `worker.rs: CancelToken` (watch channel with `CancelSource`), `AtomicBool` into providers, per-action "honoured until the commit point" | `CancellationToken`, finalize dangling tool requests | Comparable; Goose's "close unanswered tool requests on cancel" invariant (`unanswered_tool_requests`) is worth checking against our store |
| Turn record / follow-up scope | `envelope.rs: resolve_followup, ScopeVersions, DropReason`, `store.rs` single authoritative conversation store, evidence versions, revoke/unpublish | Plain message list; compaction replaces it | Docket far stronger (evidence provenance). Goose has nothing equivalent |
| Compaction | None. Only per-turn bounded snapshots; no long-conversation summarisation (grep for compact/summar finds only task summaries) | Full (0.8 threshold, in-band, context-error recovery) | Real gap, but Docket's turns are evidence-bound; naive LLM summary would break provenance. See ADAPT below |
| MCP client | None (grep: no mcp in `crates/docketd/src`) | Full (`rmcp`) | Gap for third-party tool ecosystem |
| Scheduling/reminders/vault/memory | `schedule*.rs`, `memory*.rs`, `vault.rs` | recipes/scheduler in app crate | Docket has its own, keep |
| Admission | `gate.rs: Gate` one-generation-at-a-time with interactive-over-background priority and aging (20 s) | none comparable | Docket better for single local GPU |
| Provider retry | per-provider `MailError` fatal/transient only; model path has timeout, no backoff policy | `retry.rs` | Small gap: transient-only backoff for model calls |

Docket has no router to compare; `kernel/mod.rs` (1803 lines) plus `interpret.rs/semantics.rs` is its own. Not proposing any Goose router (Goose has none separable anyway).

## 4. Decisions: orchestration

| # | Mechanism | Decision | Conf. | Evidence | Rationale / how |
|---|---|---|---|---|---|
| G1 | oi-kit-agent state-machine loop | REJECT (as dependency); keep as design reference | high | source-confirmed (`machine.rs`, `operation.rs`) | Would be a competing orchestrator and message model; 21k lines + alpha API; Docket's turn envelope and approval digest must stay authoritative |
| G2 | `Operation`/`EffectHandler` separation (host owns persistence) | ADAPT (idea) | med | source-confirmed | Already how Docket's store works; no code needed |
| G3 | Compaction (`oi-kit-context-management`) | ADAPT | med | source-confirmed (`lib.rs`, `summarize.rs`, `structured.rs`) | Take the shape: threshold on token estimate, standalone summary request, retry-on-context-error cap of 2, `StructuredSummary` that keeps file activity. Docket variant must keep evidence refs and version ids verbatim and summarise only chat prose, written into the existing kernel store as a derived record, never a second store. Only worth building if long chats become a real problem; no evidence yet |
| G4 | Provider trait + Ollama provider | ADAPT | med | source-confirmed (`base.rs`, `ollama.rs`) | Define a minimal `ModelProvider` in `kernel/model.rs` (stream, usage, context limit, cancel) so remote/OpenAI-compatible backends fit the configurable-inference goal. Keep generation cap and text-only boundary. Do not import crate |
| G5 | `retry.rs` backoff/`should_retry` | ADAPT | high | source-confirmed | ~370 lines, pure logic; reimplement transient-only retry in `model.rs` |
| G6 | MCP client (`rmcp`, not Goose's wrapper) | INTEGRATE (later, gated) | med | README + source for Goose use; rmcp not read | Add as a `Effect::External` class in `tools.rs` so every MCP tool call passes the existing digest/approval gate; stdio servers sandboxed; tool results treated as untrusted evidence. Spike only after native-control and browser work; dependency cost to measure first |
| G7 | `tool_unicode_tags.rs`, `tool_schema_normalize.rs` | ADAPT | high | source-confirmed | Cheap injection and schema hygiene for any external tool descriptions |
| G8 | `malware_check.rs` | DEFER | low | source-skimmed | Only if we launch arbitrary npx/uvx MCP servers |
| G9 | Goose tool-approval modes (`goose_mode.rs`, `ToolApproval`) | REJECT | high | source-confirmed | Weaker than `approval.rs` |
| G10 | Goose session store (`goose/src/session`) | REJECT | high | source-confirmed | Would be a second conversation store |
| G11 | `oi-kit-local-inference` (llama.cpp in-proc) | DEFER | med | source-confirmed deps | Heavy native build; Ollama loopback already works; revisit for packaging without Ollama |
| G12 | `oi-kit-acp` / ACP | DEFER | low | README-level | Possible later for IDE/external-agent interop |
| G13 | Cancel-closes-dangling-tool-requests invariant | ADAPT (audit) | med | source-confirmed (`unanswered_tool_requests`, `finalize_cancellation`) | Add a kernel test that a cancelled turn never leaves a Running action in store |

## 5. DataFusion

### Facts (source-confirmed unless marked)

- Architecture: `datafusion/expr` (logical `Expr`, `LogicalPlan`, `type_coercion`), `physical-expr` (`expressions/binary.rs`, cast, case), `physical-plan` (operators, 203k lines), `functions-aggregate` (`sum.rs` etc.), `execution` (`memory_pool/mod.rs: trait MemoryPool`, `TaskContext`), `sql` (parser/planner; can be compiled out via the `sql` feature of `datafusion` core).
- Arrow: workspace pins `arrow = 60.2.0`. Arrow is mandatory; all computation is on Arrow arrays. Decimal128 is Arrow `Decimal128(precision<=38, scale)` backed by i128.
- Decimal semantics: type coercion in `expr-common/src/type_coercion/binary.rs` (Decimal x Decimal result precision/scale rules, widening to the larger variant "while making sure we don't overflow the precision" near line 1411; float-to-decimal has explicit TODO about overflow at lines ~1606-1639). Aggregate SUM widens decimal result precision (`functions-aggregate/src/sum.rs`, test `decimal_sum_accumulator_uses_widened_return_type`) but accumulators use `add_wrapping` (`sum.rs` lines ~300, 489, 541, 612). Binary-op checked arithmetic returns `Overflow happened on: ...` errors in `physical-expr/.../binary.rs` tests for ints. Whether Decimal128 SUM wraps silently past precision 38 is not proven here; treat as an acceptance test, not an assumption. Our values (documents, <=1e12, scale <=8) are far inside i128, so risk is low but must be tested, not trusted.
- Rounding: Arrow decimal division/rounding semantics differ from Python `Decimal` + `ROUND_HALF_UP` used by `engine.py` (`result.quantize(..., ROUND_HALF_UP)`). Must be validated or the rounding stays outside DataFusion.
- Memory/cancel: `trait MemoryPool` with `grow/try_grow/shrink` and reservations; pluggable (greedy, fair, tracking). Cancellation is dropping the stream (tokio cooperative `coop.rs`; `common-runtime/join_set.rs` aborts on drop). Good fit with Docket's `CancelToken`, but cooperative, not hard preemption.
- Weight: core default features include parquet, sql, nested/crypto/datetime/regex/string/unicode/compression expression packages. Whole-workspace lock has 684 packages (upper bound). A trimmed build (`datafusion-expr`, `datafusion-physical-expr`, `datafusion-physical-plan`, `datafusion-execution`, `datafusion-functions-aggregate`, `arrow`) is plausible; there is a `wasmtest` crate which suggests the core can be compiled lean. Binary-size delta not measured (no build allowed). Expect tens of MB added to a daemon that is currently small; this must be measured in the spike.
- Churn: breaking release cadence is high; pin exact version.

## 6. Docket's deterministic table computation

Location: `/home/pc/Desktop/Rajdeep_Dev/Docket/services/document-worker/src/docket/services/tables/` (Python).

- `plan.py`: closed pydantic plan, no expressions/formulas/SQL: operations lookup, filter, sum/average/min/max, row_sum/row_average/row_min/row_max, count, group (sum/average/min/max/count, pick), columns_sum, difference/compare. Filters eq/ne/gt/gte/lt/lte/in with `row_ids` binding. Limits: 6 filters, 12 columns, 12 in-values.
- `engine.py` (1102 lines): `TableEngine` executes exactly with Python `Decimal`, refuses rather than guesses; `Operand` records every cell with `row_id, column_id, original, number, unit, locator, chunk_ids, adjustment`; `OperationResult` carries `operands`, `verification` (verified/inferred/unchecked), `rounded`, `revision`. Scope/version/hash checks via `StructureReader`.
- Semantic layer feeding it: `bound.py` (bind raw plan to a table catalog), `bindings.py`, `entities.py`, `periods.py` (437), `units.py` (514), `combine.py`, `adjust.py`, `completeness.py`, `integrity.py`, `semantic.py`.

Where DataFusion could sit: only in the arithmetic/selection kernel (`engine.py` after rows and columns are bound and units/periods verified). Everything that makes Docket correct (entity binding, period/unit compatibility, refusal rules, operand-level provenance, revision adjustments) is outside what DataFusion offers and would remain.

### Feasibility assessment

| Requirement | DataFusion fit |
|---|---|
| No model SQL | Satisfied by construction: build `LogicalPlan`/`Expr` from our typed plan via the DataFrame/builder API; compile out the `sql` feature to make SQL impossible |
| Entity binding, `row_ids` | Feed only pre-bound rows into a `RecordBatch` with a `row_id` column; DataFusion never decides entity matching |
| Period/unit compatibility | Verified before execution in our code; DataFusion would see already-homogeneous decimals |
| Operand-level provenance | Needs `row_id` carried through; `sum` loses operands, so operands must be listed from the selection step (filter result) not from the aggregate. Doable: run filter plan to get row_ids, then aggregate over those |
| Exact decimal + HALF_UP rounding | Partial; needs spike |
| Refusal semantics (missing cell = refuse, not null-skip) | SQL null semantics skip nulls; we must pre-check nulls and refuse. DataFusion adds nothing here |
| Performance | Our tables are small (tens to thousands of cells, <=6 filters). Python Decimal is already microseconds to milliseconds. DataFusion would add no measurable speed and costs startup, binary size, and an Arrow conversion |
| Language boundary | engine is Python; Rust-owned compute is the stated long-term direction, but the engine lives with the Python intelligence stack today. Using DataFusion implies the Rust daemon owns execution and the Python worker becomes a producer of bound plans |
| Verification burden | Rewriting 1.1k lines of passing, evaluated logic to gain nothing numerically; risk of regression in the 20/20 computational oracle |

### Verdict: DEFER (evaluate-only). Confidence high that it does not pay today; evidence source-confirmed for DataFusion, source-read for Docket.

Reason: the correctness-critical parts are outside DataFusion; the arithmetic is tiny; wrapping/rounding/null semantics differ from our refusal rules; dependency and MSRV cost is large. It becomes interesting only if Docket needs relational joins/windowing across many large tables, multi-table analytics, or Parquet/CSV pushdown over big spreadsheets, or when the engine moves to Rust anyway. In that case consider the lighter alternative first: `rust_decimal` or a hand-written i128 fixed-point (Docket already has `kernel/tools.rs: Decimal(i128)` with scale 1e8 for the calculator) for a Rust port of the typed executor, rather than a full query engine. That is a better "Rust-native compute" path than DataFusion.

### Concrete small spike (time-box 1 day, throwaway crate outside the workspace, not wired to production)

1. New scratch crate `spikes/df-exec` with `datafusion` pinned, `default-features = false` (no sql, no parquet), plus `arrow`.
2. Build a `RecordBatch` from 3 existing fixture tables (take them from the oracle set used for the 20/20 computational-core validation) with columns: `row_id Utf8`, value `Decimal128(38, s)`.
3. Implement 4 typed ops via the DataFrame API only: filter by `row_ids`, sum, average, difference of two bound cells. No SQL.
4. Differential test against `engine.py` outputs on those fixtures plus injected cases: large magnitudes (1e12 at scale 8, thousands of rows summed), averages needing HALF_UP at 2 dp, empty/null cell (must not be silently skipped), mixed scales.
5. Record: binary size delta of a `--release` build vs. empty tokio binary, clean build time, peak RSS, per-query latency, number of deps added (`cargo tree | wc -l`), and whether Decimal128 SUM overflow errors or wraps.
6. Go criteria: byte-identical results on all fixtures, overflow raises error, binary delta < ~15 MB, no new C/C++ build step. Otherwise close as REJECT-for-now and record the numbers.

## 7. Summary table

| Mechanism | Decision | Confidence | Evidence |
|---|---|---|---|
| Goose agent loop (oi-kit-agent) | REJECT (reference only) | high | source-confirmed |
| Goose session store / approval modes | REJECT | high | source-confirmed |
| Compaction algorithm | ADAPT (only if needed; evidence-preserving) | med | source-confirmed |
| Provider trait shape | ADAPT into `kernel/model.rs` | med | source-confirmed |
| Retry/backoff | ADAPT | high | source-confirmed |
| MCP client via `rmcp` behind Docket's approval gate | INTEGRATE later (spike) | med | partly README |
| Unicode-tag and schema-normalise helpers | ADAPT | high | source-confirmed |
| Malware check, ACP, in-proc llama.cpp | DEFER | low-med | skimmed |
| DataFusion as table executor | DEFER (spike proposed) | high | source-confirmed |
| Docket permissions/evidence/envelope | KEEP, stronger than Goose | high | source-confirmed |
