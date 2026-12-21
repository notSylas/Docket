# INT-01 — semantic binding, operation validation and safe routing (2026-12-21)

Baseline `e15da93`. Branch `consolidation/wp1-canonical-2026-12-21`. Status: **PARTIAL** (see the end).

## Production changes
| Module | Change |
|---|---|
| `tables/periods.py` | `resolve_period`, `bind_period` (exact / contextual / ambiguous / contradictory / missing), `list_bound` (a list of months equal to one named year, quarter, half or range), `coverage_year` (a file-name year counts only if the table's own period column is complete, names no other year and nothing in the file says fiscal), `period_key` for whole files and bare years, `baseline_index` (the user's stated direction), `aggregate_rows` |
| `tables/question.py` | temporal grounding uses the above, with a reason when the period is contradictory or ambiguous; `check_operation_intent` runs after every more specific check; a double-count refusal when a printed total and the rows it totals are summed together |
| `tables/query.py` | combine path uses the same temporal grounding and intent check; percent change takes its base from the question's direction and refuses a year against a month; refused generations and model outages are terminal |
| `tables/combine.py` | a percentage-point question is not a percent change |
| `tables/plan.py` | "no operation fits" is marked `category=not_applicable` |
| `query/unified.py`, `service.py` | "how much" routes to tables only when a stored table holds an entity the question names; prose fallback after `not_applicable` (only under `table_period_binding`); terminal handling of refused generations and outages |
| `infra/inference/gateway.py` | `GenerationRefusedError`: a cap refusal is no longer reported as an Ollama fault |
| `crates/docketd/src/kernel/mod.rs` | `model_calls` counts requests that were sent; a turn cancelled while waiting for the slot counts none |

No new flag. Flag mapping and default-behaviour notes: `docs/development/CONFIGURATION.md`.

## Contracts
- A plan period is accepted when it is the same month and year in another format, or a month whose year the question or the file establishes. A different month, a different year, a month with several possible years, a fiscal label and "the year, not the month" are not.
- A file-name year is not proof. It is used only with a complete period column and no fiscal wording.
- A change from X to Y uses X as the base even when X is later. Without a direction cue the earlier period is the base. A year against a month, a zero or negative base and incompatible units are refused (the last two already were).
- The aggregate must be the one the question asks for. A stored column named for the measure (`avg_stay_days`), a lookup of a published total, and questions with two competing intents are not judged.
- Table path ends in a typed refusal only for a refused generation or a model outage; the ordinary path is not tried after either.
- Prose fallback is allowed only for `not_applicable`. Ambiguous entity, invalid or mismatched plan, missing operand and every other refusal keep their terminal limitation.

## Deterministic results
Python suite: 4796 passed, 27 skipped (before this work the same suite had 8 failures that were mine or environmental, all fixed). Rust `docketd`: lib, integration and kernel tests pass. New file `tests/unit/test_int01_semantics.py`: 56 tests with invented names and values, covering equivalent and substituted periods, ambiguous years, a fiscal label, month lists, partial and fiscal coverage, direction both ways, percentage points, printed totals, 15 operation-intent cases including the SUM-to-AVERAGE mutation, routing with and without a stored entity, fallback categories, a typed generation refusal and the table path not swallowing it.
Mutations of the one oracle plan the validator accepts (`results/mutations_kernel_alpha.json`): 8 of 8 wrong plans refused, including sum to average (before: accepted, -60).

## Thirteen cases
"Replay" = hand-written correct plan through the real validator and engine, no generation. "Real" = the actual model and pipeline, kernel-alpha profile.

| id | before | after | status |
|---|---|---|---|
| a018 | text route, "I don't know" | routed to the table, real plan correct, 3714 MWh cited | **Fixed in real end-to-end** |
| a019 | refused (month not in question) | replay answered with Kestrel Ridge 25.3 under the temporal flag | Fixed under replay only (flag was already available; it is off in the evaluated "candidate" profile) |
| a038 | refused | real: 33,579 MWh cited | **Fixed in real end-to-end** |
| a049 | wrong model plan; correct plan ambiguous_table | replay answered 1,555,050; the model's plan was not re-run | Fixed under replay only |
| a053 | table limitation replaced the prose answer | replay reaches the prose route; earlier WP-11 run showed the model answers it correctly; not re-run | Partially fixed |
| a058 | ambiguous_table | replay answered 10,496,500 | Fixed under replay only |
| a059 | order not established | real: 5.94%, both operands cited | **Fixed in real end-to-end** |
| a072 | order not established | candidate flags: -12.98% by replay. Full kernel-alpha: both operands cited, no combined figure | Partially fixed |
| a073 | wrong model plan | unchanged (no argmax in the vocabulary) | Unresolved |
| a075 | model chose the wrong filter column; oracle -360 | unchanged; kernel-alpha shows the two operands without a combined figure, as at baseline | Unresolved (no regression) |
| a078 | wrong plan, generic PDF headers | unchanged | Unresolved |
| a085 | docx tables unsupported | unchanged | Unresolved (out of scope) |
| a097 | limitation | now falls back to prose (not_applicable) instead of a limitation; the answer was not generated | **Unverified risk**: the prose route could state the unupdated total |

No case regressed in the replays. a097's changed path is the one behaviour I could not check with the model.

## Generation use
Ledger lines 18-33 (16). **13 of them are failed requests to a model named `null` (HTTP 404, no tokens generated)**, caused by my profile loader passing a null setting through; the ledger counts a request when it is sent, so they are charged. 3 real qwen3:14b generations remained and were spent on a018, a059 and a038 (one each). The cap of 16 was not exceeded. Total ledger: 33 (Activity 1: 6, WP-11: 11, INT-01: 16). Because of the loss, a019, a049, a053, a097 and the direction-reversal and missing-year probes were not run with the model.

## Authorization and citations
Routing reads only the structure records of versions already in the authorized scope; `names_stored_entity` receives those records and nothing else. No change touched scope resolution. Every answered replay and real case carries operand citations (checked in the stored results). The existing authorization tests pass.

## Environment finding
The shared worker environment preloads the earlier checkout's `ledger` module (`docket_inference_ledger.pth` points at `Local_Agent/app/alpha`). Its default log is the historical one unless `ALPHA_GEN_LOG` is set (the launchers set it). I did not change the environment; the one test affected now loads the ledger by path.

## Remaining blockers
- Real-model checks of a019, a049, a053, a097 and the direction and ambiguity probes (4 or more generations needed, 0 left in this assignment's cap).
- a072 and a075 give operands without a combined figure under the full kernel-alpha profile; cause not investigated (a physical-unit or recovery setting is the likely difference from the candidate profile).
- Vocabulary gaps (a073, a078, a097), docx execution (a085) and model binding errors (a075, a049's model plan) are untouched by design.
- Nothing here is qualification evidence; all thirteen cases are development cases.

## Next package
Qualify the temporal and routing changes on a new set (protocol in `QUALIFICATION_PROTOCOL.md`), first spending a few generations on the unverified paths above; then the plan-vocabulary package (argmax by group, cross-column totals, table plus prose update) and docx tables.

INT-01: **PARTIAL**. The semantic contracts and refusals are in and tested, three failures are fixed end to end, but only three real-model checks were possible and two cases are only partly fixed.
