# Activity 1: integrated runtime verification (2026-12-21)

Real product path: `tooling/launch/kernel.sh start` (the way `./docket start --no-app` starts it) -> `docketd` -> supervised Python worker -> Ollama `qwen3:14b`; scratch library `~/docket-verify-2026-12-21` (4 sample documents); the live library was not touched. Requests went through the daemon's HTTP API on its Unix socket, the same calls the windows make. Generation cap 6, counted in `research/ledgers/docket-generations.jsonl` (lines 1-6). Scripts here.

| Check | Result |
|---|---|
| Daemon start, worker start, Ollama, models | up in about 11 s; worker reports `qwen3:14b`; embedding `qwen3-embedding:0.6b` loaded on first import; import of 4 documents cost 0 generations |
| Kernel API | `/v1/kernel/about`, `/v1/kernel/turns`, `/v1/kernel/cancel` answer; capabilities listed |
| Numeric question (kernel turn) | "What was the revenue in March in Harbor-Sales-2026.xlsx?" -> `10450 USD`, cited cell `chk_57457fd5` (row 4, Revenue 10450): correct. 2 generations (kernel proposal, worker), 7.8 s (cold model) |
| Follow-up, same conversation | "And April?" -> `11200 USD`, cited: correct, 3.1 s, 2 generations |
| Unanswerable (SSE `/v1/ask`) | "revenue for June" (sheet holds January-April) -> "I don't know based on the available evidence.", `abstained: true`, no citations: correct. 2 generations (table plan, answer) |
| Streaming | SSE `phase` events then 10 `delta` events then `result`; first token 4.56 s (thinking on), then about 20 ms apart |
| Error propagation | empty utterance 400 typed; malformed JSON 400; missing field 422; unknown task 404; unknown import 404; cap exhausted: kernel turn `budget_exhausted` ("allowance is used up"), worker path 502 `worker_error` |
| Cancellation | queued turn cancelled while another held the generation gate: 0.6 s, no proposal event, 0 generations (ledger shows exactly 2 for both turns); import cancelled 0.4 s after start: state `cancelled`, 0 partial documents, no orphan process |
| Desktop windows | egui window `Docket` (1440x900) mapped and held a socket to the daemon; Tauri window `docket-kivon` mapped and held a socket. Neither was visually inspected (no screenshot tool); no UI interaction was driven |
| Graceful shutdown | `kernel.sh stop`: 0.4 s, socket removed, no `docketd`, worker, import or window process left |
| Not exercised (budget) | a prose passage question; cancelling a request after its model call has started; the voice path; Gmail; the browser tools |

## Observed failures and where they come from
1. **Cap refusal reported as an Ollama fault.** Worker path returns 502 "Unexpected error communicating with Ollama (model='qwen3:14b'): private-alpha generation cap reached". `docket/infra/inference/gateway.py:219` `_translate_error` wraps the guard's `RuntimeError`.
2. **A refused generation is swallowed by the table path.** Log: "table query failed; using the ordinary path" with the cap error; the question then continues on the ordinary path. `services/tables/query.py:822`; also `services/query/service.py:1281`. With a real failure of the plan call the same fallback hides the cause from the caller.
3. **`model_calls` is not the generation count.** A cancelled turn that never reached the model reports `model_calls: 1`. `crates/docketd/src/kernel/mod.rs:898` increments before the call is made; only the ledger is a reliable count.
4. **Two error shapes.** Framework rejections (malformed JSON, missing field) return plain text; application errors return `{"error":{code,message,request_id}}`. Axum extractor rejections on `/v1/kernel/turns` and `/v1/ask` (`crates/docketd/src/api.rs`, `kernel/mod.rs:1740`).
5. **File-name year taken as a value.** The numeric answer's `values` list includes `{"number":"2026","unit":null}` (from "Harbor-Sales-2026.xlsx"). Harmless here; a number with no unit beside the real answer can be mistaken for an operand by later arithmetic on "those values".
6. **Route races the worker handshake.** `GET /v1/config` (like other feature-gated routes) answers 404 `unsupported` in the first seconds after start, before the worker's feature list is known. `crates/docketd/src/api.rs` feature checks on `st.worker.meta()`.

These smoke tests show the path runs end to end on 3 questions. They do not measure accuracy.
