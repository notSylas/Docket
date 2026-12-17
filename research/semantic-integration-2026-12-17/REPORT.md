# Evidence-driven integration and safety recovery

17 December 2026, Asia/Kolkata. **NO-GO for independent screening; not production-ready.** Working, reversible improvements are implemented, but matched answerable accuracy remains 5/6 and anaphoric arithmetic still requires trusted conversational operand context. This report supersedes no historical evaluation result.

## Implemented corrections

| Finding | Verified correction |
|---|---|
| `['Apr','Apr','May','Jun']` accepted for April–June | Check duplicate canonical month numbers before set completeness. Abbreviation aliases cannot conceal duplicates. Ordering remains irrelevant. |
| `FY2025-00` inferred April 2025 | Capture and validate both fiscal-year endpoints against the printed calendar; reject inconsistent labels across filename/sheet. Short/full endpoints, century rollover, January starts and conflicting fiscal labels are covered. |

Both failures were reproduced before editing: [before](results/counterexamples-before.json), [after](results/counterexamples-after.json). Permanent regressions and generated nearby cases are in `backend/tests/unit/test_semantic_integration_properties.py`. No counterexample-specific values are hardcoded into implementation.

Three new settings default to **false**: `semantic_recovery_enabled`, `temporal_normalization_enabled`, `physical_units_enabled`. The existing planner and Decimal engine remain. Existing production defaults are unchanged; the two period-helper corrections tighten the already experimental period-binding path.

- **Temporal normalization:** integrated the evaluated Recognizers TIMEX proposal adapter into plan grounding and actual cell matching. Explicit years cannot replace unknown source years; inheritance needs source-backed fiscal/calendar context. Relative/FY expressions and ambiguous slash dates defer. Original labels/locators remain intact. Review added strict date-valued source boundaries so “May Services” and “May Investments” cannot become the same entity. Entity synonym normalization was not experimentally proven and was not added.
- **Physical units:** integrated the evaluated allowlisted Pint factor adapter into cross-table scalar combinations, retaining Decimal calculations. Original values/units/operands and normalized values/factors/target units are recorded separately. Real source cells demonstrate 1 kg − 500 g = **0.5 kg**. Currency scales retain their existing handling; no exchange-rate conversion exists. Counts are distinguished through typed count operations. Unknown dimensions remain unknown. Percentage differences are labelled percentage points; relative percentage change remains different, and percentage addition is refused.
- **Completeness and fallback safety:** complete named tabular sources now reach the existing calculator instead of being routed immediately to text. Every resolved source group must contribute; explicitly requested numeric headers must be represented by operands. Filenames are masked before checking measures. A failed structured request terminates with clarification/refusal instead of generating unverified table arithmetic. A model-proposed report cannot silently replace a requested sum; dimensional incompatibility is explained from bound units.
- **Filename identity:** daemon testing exposed a two-token stem threshold that ignored literal `MassA.csv`. The existing filename resolver now accepts exact full short filenames under the opt-in, including mixed short/long source lists. It retains boundary matching, unavailable/unknown-source handling, source variants, and authorization. No new filename resolver was built.
- **Follow-ups:** month-only substitutions use prior **user requests**, followed by fresh planning/source/version authorization. Actual chained responses were tested. Self-contained period/measure/entity/operation changes also replan normally. Assistant figures are not evidence. Unresolved intervening turns cannot revive stale intent. “Add that…” arithmetic and implicit measure/entity substitutions are explicitly deferred; the current wire protocol carries prose history rather than a trusted operand record.
- **Ambiguity/conflicts:** existing rival-table, repeated-label and entity checks remain authoritative. Equally plausible conflicting tables refuse; different named periods or actual/budget classifications are tested separately. No arbitrary source preference or new general conflict adjudicator was introduced.

## External components and rejected integrations

Runtime opt-in components are **Pint 0.26.2** and **Recognizers-Text date-time 1.0.2a2**, with the reviewed transitive versions pinned in `backend/pyproject.toml` under `semantic-experiment`. Recognizers uses the evaluated process-local emoji compatibility shim; installed packages are unmodified. **Hypothesis 6.177.1** is a development dependency. Existing license audits/notices remain in `../external-tech-eval/`; no new dependency downloads or backend-environment installations occurred. Tests and experimental workers use the existing isolated research environment, inheriting existing backend dependencies read-only.

The DAG planner is not integrated. DuckDB/DataFusion and other reviewed frameworks add no new runtime dependency or code path. Their historical artifacts remain unchanged. No new models, external inference, voice, web, UI or desktop-control functionality was added.

## Tests and review

**681 unique relevant tests passed; one historical recorded-output test was deliberately deselected.** Latest checks comprise 443 core/source-resolution tests plus two subsequently added generated properties, 200 ingestion/integration tests, 31 existing KIVON tests and five existing daemon privacy/resilience tests. The final property/regression module alone reports **57 passed**. Relevant logs are in `results/`.

Hypothesis exercises fiscal starts, endpoint forms, duplicate month aliases, date formats/changed years, equivalent quantity/currency scales and question phrasing. A generated real-ingestion test changes row/column order and document names while checking actual engine sums and cell provenance. Tests also remove operands, add rival sources, change classification/operation/entity, and revoke source authorization between actual conversation turns.

Read-only review produced [final-review.diff](results/final-review.diff). Corrections discovered during implementation/review—text-encoded numeric columns, filename/measure confusion, stale conversational intent, date words inside entity names and exact short filenames—were followed by affected regression reruns. Source identity for the final matched daemon run agrees with the active implementation. Known historical full-suite import-order collisions remain outside this change; no whole-backend green result is claimed. KIVON verification covers its typed gateway/local socket behavior, **not human voice acceptance**.

## Real-daemon comparison

Eight matching exposed development requests used the same source versions and model digests. A/B are the preserved prior real-daemon runs, not regenerated benchmarks. C was rerun completely on the final reviewed source. The six answerable requests cover lookup, sum, difference, ratio, two-document reporting and an anaphoric follow-up; controls cover a missing period and incompatible dimensions.

| Metric | Production baseline A | Frozen three-flag B | Integrated C |
|---|---:|---:|---:|
| Strict answerable correctness | 3/6 | 5/6 | **5/6** |
| False refusals | 2 | 0 | **1** |
| Partial answers | 1 | 1 | **0** |
| Wrong numeric answers observed | 0 | 0 | **0** |
| Strict control correctness | 1/2 | 1/2 | **2/2** |
| Unsupported material unit-case claim | 0 | 1 | **0** |
| Correct-answer median wall time | 5.153 s | 2.092 s | **2.223 s** |

C supplies both June revenue and energy with citations, and explains why USD and kWh cannot be summed. B's previously numerically correct “sum of that…” answer came from the text path; C now refuses that unresolved reference. This is a real coverage tradeoff, not a correctness gain to conceal. The net answerable score is unchanged.

Additional final observations: a real May→June→explicit Cost conversation produces **200.20**, **300.30**, and **90.30** from newly read source evidence; a wrong-year request abstains; the explicit-date adapter returns **123.40 USD**; the physical adapter returns **0.5 kg**. The initial physical refusal and intermediate measure-change failure are preserved alongside corrected reruns. Scripted unit tests do not substitute for these autonomous Qwen3 runs.

These are small, developer-reviewed development subsets. A/B and C occurred at different times, and model-loading/system conditions were not controlled sufficiently for a latency claim. Post-review timings varied substantially; all raw timings are retained. There is no independent qualification or new complete product benchmark. [Raw daemon records](results/daemon-raw.jsonl), [summary](results/summary.json), and [rubric](summarize.py) preserve requests, actual preceding answers, responses, citations, timings and per-request calls.

## Inference consumption and preservation

**28 additional generations; cumulative 73/80; seven calls remain.** Breakdown: initial daemon cases/chains 11; adapter diagnostics/reruns three; post-review validation seven; final matched rerun seven. Every actual `ollama.generate` dispatch is recorded before invocation, including any retry; there were no uncounted repairs or verification generations. Local ingestion/retrieval embeddings are separate from the document-model generation budget. New non-streaming token metadata is recorded when returned; historical token usage is unavailable. GPU inference workloads ran sequentially.

The original 45-call ledger and all historical evaluation artifacts were preserved. Verification checked **214 historical artifacts and 314 voice-rd files**, with zero changes. Branch and pre-existing work are preserved. No independent/private/sealed questions or founder library were accessed. No destructive Git operations, new worktrees, commits, pushes or merges occurred. `frozen-src/` is an archival source copy, not a Git worktree.

## Remaining blockers and checkpoint

The candidate does not satisfy the 95% objective even on this tiny answerable subset. Trusted anaphoric operands, implicit entity/measure changes and general multi-operation completeness remain unresolved. The completeness check covers explicitly named numeric headers and source groups; it is not proof of arbitrary natural-language request coverage. General entity synonyms, all fiscal/locale conventions, and compound or case-sensitive physical units are not proven. The existing extraction layer can lose physical-unit case, so the adapter does not guess an energy conversion from ambiguous canonical labels. Broader text-only ambiguity/conflict handling and large-evidence completeness remain unqualified.

**Decision: retain experimentally; NO-GO for independent screening and production.** The concrete bottleneck is no net answerable-accuracy gain plus the missing trusted conversational calculation representation. [CHECKPOINT.json](CHECKPOINT.json) records an experimental reproducibility checkpoint, not an approved qualification freeze. It pins source, settings, model digests, daemon, environment identity, artifacts and the budget for founder review.

## Reproduction

From repository root, use the already isolated environment and local scratch settings:

```bash
export PYTHONPATH="$PWD/backend/src"
export DOCKET_DATA_DIR=/tmp/dk-semantic-reproduction
export DOCKET_EMBED_TOKENIZER=heuristic
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
research/external-tech-eval/.venv/bin/python -m pytest \
  backend/tests/unit/test_semantic_integration_properties.py -q
research/external-tech-eval/.venv/bin/python research/semantic-integration-2026-12-17/verify.py
```

Existing/new integration commands and their working directory are recorded in [reproduce-tests.sh](reproduce-tests.sh); local IPC is required. They perform no live inference. Optional dependency installation belongs in a separate environment using the audited, hash-locked wheels from the completed evaluation, never by changing production defaults.

Live drivers are `prepare_adapters.py` and `run_daemon.py` (`--adapters`, `--matched-final`, or `--post-review`). They require local Ollama and the pinned existing daemon/models. The matched driver reuses the original synthetic scratch library; adapter preparation makes a separate scratch library. Drivers append to the new ledger and enforce the cumulative ceiling. With **seven remaining calls**, do not reset a ledger or attempt a full rerun expecting unlimited retries. Deterministic verification remains available without inference.
