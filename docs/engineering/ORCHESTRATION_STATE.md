# Orchestration state (turn contract, conversation authority, cancellation)

Scope: ORCH stage. Source-backed; no model calls were made.

## Turn flow today
- Desktop: `apps/desktop/src-tauri/src/daemon.rs:58` posts `POST /v1/kernel/turns` (body: utterance, request_id, documents, stream, channel `webview`, conversation_id). The kernel (`crates/docketd/src/kernel/mod.rs`, `turn_with`) loads/creates the conversation, plans, and for documents dispatches `documents.ask` to the worker through `Tasks::submit` with `history: vec![]` (mod.rs, "No history: the worker answers this question").
- CLI chat: `apps/cli/chat.py:35` uses the same kernel route.
- Voice (KIVON): `services/voice/kivon/gateway.py` routes itself and calls `docketd /v1/ask` directly (gateway.py:485, `filtered()` at :285 builds `history`). It does not use the kernel route.
- `/v1/ask` and `/v1/tasks` are the engine entry points; `/v1/ask` is a thin adapter over a task (`api.rs` ~l.440).

## Authoritative conversation store
- Desktop and `/v1/kernel/turns`: the kernel `Store` (`kernel/store.rs`: `Conversation`/`Turn`/`Action`/`Evidence`, one JSON file per conversation plus `journal.jsonl`). Turns carry cited evidence version ids; `Kernel::context` (mod.rs ~741) revalidates them against the worker and revokes stale answers (`store::revoke_in`).
- Voice: the gateway's own JSON store (`services/voice/kivon/conversations.py`, `Store`) plus in-memory working state. This is a second store with its own history; it is NOT reconciled with the kernel store. Not changed here (would be a new migration; services/voice is outside this task's write scope for risk reasons).

## Added in this stage
- `crates/docket-proto/src/turn.rs`: `TurnEnvelope` (v=1; turn id, session, input, `ConversationRef{store,conversation_id}` (a reference, not a copy), `FollowUp{bound,dropped}`, `EvidenceScope`, permissions, capability, model config ids, cancel id, `GenerationAccounting`, `ExecutionState`, tool results, final `AnswerOutcome`). All but `v/turn_id/input` optional, unknown fields ignored. `AnswerOutcome` uses the INT-05 names; `allows_fallback` matches `services/outcome.py`.
- `kernel/envelope.rs`: `resolve_followup(turns, scope_versions)` (version binding; a reference whose version is not in scope is dropped and recorded as `version_not_in_scope`, `superseded_by_new_version` (with the replacing version) or `derived_from_dropped`; unpublished/revoked/running turns never bound) and `outcome_of(status, worker_outcome)`.
- Wiring: `/v1/kernel/turns` results now include an additive `envelope` field; the journal's `turn_finished` records `outcome`. `Turn.outcome` (optional, serde default) stores the worker's `answer_outcome` unchanged. Existing routes untouched.

## Cancellation trace
desktop cancel / client disconnect (`CancelOnDrop`, mod.rs) -> `Kernel::cancel`/`stop` -> `Active.stop`+`model` tokens + `request_cancel(task)` -> `Registry` marks `cancelling`, drops later deltas -> `WorkerHandle::call` sees the token, `terminate` (SIGTERM, then SIGKILL of the worker process GROUP, `worker.rs` ~l.540-620), worker restarted without backoff. Existing end-to-end tests (`tests/api.rs`: cancel_stalled_worker..., stale_late_result_after_cancel..., wait_dead) already prove no result is published, no orphan process, bounded time.

Gaps found and fixed (Rust):
1. After a task finished, the kernel could still run `cross_check` (a second source = a fallback route) even if the turn was stopped, or the worker outcome was `authorization_failure`/`infrastructure_failure`. Now a stopped turn finishes `cancelled` before anything else; no-fallback outcomes skip the cross-check.
2. A worker result whose own `answer_outcome` is `cancelled` was published as a successful task. `tasks::outcome` now turns it into a `Cancelled` task with no `Result` event.
3. The turn envelope outcome is `cancelled` for cancelled and superseded turns and can never be `complete`/`partial`.

## Not closed
- Python-side inference abort: the daemon kills the worker process group; whether the model server (Ollama/llama.cpp) stops generating is unverified (`inference_stopped: unverified`). No cooperative cancel token inside `QueryService`.
- Voice gateway: separate conversation store and `/v1/ask` path; its cancel only reaches its own LLM calls. A single turn entry for voice is deferred.
- `resolve_followup` is a tested helper but not yet called from the live turn path: the scope's name->version map needs the worker's current document versions (`documents.list` does not return version ids), so live wiring needs a worker field. Existing `Kernel::context` revalidation remains the live mechanism.
- `generations.limit` and `model_config_ids` are not populated (the gate/ledger own them).
- `docketd --test kernel` has one failure that predates this work: `mnemosyne::a_deadline_reminder_fires_once_and_not_again_after_a_restart` (also fails on clean HEAD).
