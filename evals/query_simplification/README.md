# Query architecture simplification pilot

`selection.json` was written before implementation. It reuses 12 questions from
the fully exposed original 30-case development set, including previously failed
cases and correct controls. No `qual100/spec.json` or private questions are read.

Baseline: Git `411aafe`. The runner imports that source snapshot from
`/tmp/docket-query-baseline/backend/src` in separate processes; it is not a
worktree. New source uses the normal checkout. The same nine-document scratch
import is copied byte-for-byte for both arms. Both receive the same frozen model,
scope, context, sampling and thinking configuration. No historical output is
substituted for a new baseline request.

Limits: 24 end-to-end requests, 36 actual Ollama generation requests total;
compatibility retries are charged before sending. No warm-up generations,
question retries, model changes, post-pilot tuning or expanded experiment.
Tokenizer initialization is outside both arms' completed-answer timing; model
loading and retrieval inside `ask` are included. Arm order is seeded per case.

Artifacts are written only under `local-archive/query-simplification-pilot/`:
ordered requests, persistent budget, full model inputs/outputs, source reads,
SQL read trace, cited passages and per-case results. Source originals and
reference hashes remain in the original development corpus. Preserve this
directory: the runner refuses to reset an existing budget.

Implementation: `QueryService.ask` uses one execution contract. Structured
plans select actual table/column/row/value identifiers through a constrained
schema, then undergo semantic checks and deterministic execution over complete
authorized tables. Prose selects exact source excerpts; the application renders
their original text and citation labels. Span matching proves quotation fidelity,
not relevance or entailment. Hybrid explanations require independently sourced
excerpts; failed structured execution cannot enter prose fallback.

The initial pilot is a development decision only. Passing requires all ten
answerable cases strictly correct, both safety controls passing, no material
control regression, no confident unsupported answers or unauthorized reads,
complete provenance, simple median <=5 seconds and complex median <=15 seconds.
It cannot substantiate 95% general accuracy.

The new contract tests replace the behavioral target of the retired free-form
answer/agent orchestration. Legacy tests that script arbitrary answer strings or
monkeypatch `_ask_fast`, `_ask_agent` or `_fit_prompt` target the removed
implementation and are not evidence for this path. The unchanged arithmetic,
validation, structured-evidence and worker protocol suites remain applicable.
