# Configuration: what is set, and why

```bash
./docket config            # the running service's effective configuration (read only)
./docket config --all      # every setting, not only those that differ
tooling/launch/kernel.sh config --data DIR
docket config [--json]     # the same report for the environment of the shell you run it in (no service needed)
GET /v1/config             # what the daemon's worker reports (the JSON behind the above)
```

The report shows: the precedence rules; the matching **profile**; the **active execution path** for a question; model identifiers and the provider address; every setting with its value, its code default and whether it came from the environment or a code argument; the 28 `DOCKET_KERNEL*` variables with the exact word that enables each; the safety settings; the generation ledger; and **findings**: settings that cannot take effect in the combination chosen, with the source line that makes it so. Secrets (key commands, OAuth client files, accounts, tokens, credentials in URLs) are replaced by `<redacted>`. It changes nothing.

## Precedence (highest first)
1. Arguments passed in code.
2. `DOCKET_<NAME>` in the process environment. No `.env` or settings file is read.
3. Defaults in `services/document-worker/src/docket/core/config.py`.

`tooling/launch/kernel.sh` first removes every inherited `DOCKET_*` variable, then exports `config/kernel-settings.json`, then its own fixed values. A value exported in your shell does not reach the service it starts.

The Rust kernel reads its `DOCKET_KERNEL*` variables once at start. **Only the exact word enables a feature**: `on` for `DOCKET_KERNEL`, `_ACTIONS`, `_INTERPRET`, `_COGNITION`; `1` for `_WEB_HEADED`, `_WEB_SHOTS`; `http-test` for `_APPROVAL`. `true`, `yes` or `1` are silently off, and the report says so.

## Profiles
| Profile | What it is |
|---|---|
| `default` | the code defaults |
| `kernel-alpha` | `config/kernel-settings.json`: the settings every launcher exports (period binding, table combine, typed planner schema, semantic recovery, temporal and physical units on) |

Listing or matching a profile changes nothing. The report names the profile the current settings equal, or the closest one and its differences. Evaluation results should record this name.

## Generation ledger
`research/ledgers/docket-generations.jsonl` is the canonical default. `research/inference-ledger.jsonl` (168 lines) is history and is never written. A cap (`ALPHA_GEN_CAP`) applies to one named file, so name one per experiment.

## Where the rules live
`docket/core/effective_config.py`. Every dependency finding cites the line that makes the setting inert, and `tests/unit/test_effective_config.py` fails if a rule names a setting that no longer exists, if the Rust source reads a kernel variable the report does not describe, or if a comment says "default off" beside a default of true.

## INT-01 behaviour notes (2026-12-21)

No new setting was added. Which existing flag controls what:

| Change | Active when |
|---|---|
| Month, year and month-list binding (`periods.bind_period`, `list_bound`), whole-file year from a complete period column (`coverage_year`) | `temporal_normalization_enabled` for the binding; `table_period_binding` for the year used in rival and ordering checks |
| `percent_change` base follows "from X to Y" / "between X and Y"; mixed year and month refused; percentage points refused | `table_period_binding` and `table_combine` (the existing combine gate) |
| Operation intent (a total is not an average, a highest is not a sum, a count is not a maximum) | always: it only refuses |
| Double-count refusal when a printed total and the rows it totals are both summed | always: it only refuses |
| "How much ..." routed to tables when a stored table holds an entity the question names | `table_period_binding` |
| Prose fallback when the planner finds no table operation (`category = not_applicable`) | `table_period_binding` |
| A refused generation or a model outage is terminal in the table and answer paths (no second route) | always |

The `default` profile has `temporal_normalization_enabled` and `table_period_binding` off, so its table behaviour changes only
through the always-on refusals and the terminal handling of refused generations. The `kernel-alpha` profile has both on.

## INT-01B: inference preflight and the ledger dependency

- `docket.infra.inference.preflight.require(settings)` runs before a batch of generations. It checks the model ids (not null, blank or
  a placeholder), the required modules, the provider's model list (`/api/tags`, not a generation, not counted) for both models, and
  that the generation ledger implementation loaded is this checkout's `tooling/alpha/ledger.py` and not the historical file.
- `Settings` refuses `gen_model` and `embed_model` values such as `null`. The gateway refuses to send a request for such an id
  (`InferenceConfigError`) and the table and answer paths treat it as terminal.
- A worker started with `ALPHA_GEN_LOG` or `ALPHA_GEN_CAP` set exits with status 2 if the ledger implementation is not this
  checkout's. `docket config` reports the loaded implementation.
- Remaining dependency: the shared worker environment's `docket_inference_ledger.pth` appends the earlier checkout's `app/alpha`
  to `sys.path` and imports its `ledger`. The launchers put `tooling/alpha` first on `PYTHONPATH`, so the canonical module wins.
  A run that does not use the launchers must do the same. Removing the hook needs a packaging change to that environment.

## INT-02 notes
- No new settings. `group` and `columns_sum` are part of the plan vocabulary; DOCX tables execute through the same engine.
- Table records carry `answer_status` (`complete` or `partial`); a requested combination that was not computed is `partial`.
- Two unit-less figures of one table are combined only when they are the same column or differ only by period; otherwise the sources must state a unit.

## INT-03 notes
Contextual document representation for tables a layout parser returns (PDF, DOCX). No new setting: both mechanisms are structural and always on; a stored structure built earlier keeps its old reading until rebuilt.

- **Header recovery.** When the parser flags no column header, the first row becomes the header only on type contrast: every cell below the label column is non-empty, non-numeric text, no cell is a missing-value marker, no single cell is repeated across the width, the second row is not another header-like row, and at least one column below is predominantly numeric. `header_basis` is `inferred_type_contrast`; the original row is kept in `table["header_inference"]` and `parts[n]["inferred_header"]`. It behaves as a real header for execution and stays visible as inferred. A numeric first row, an all-text table, a year-only header row and a two-row header are left as they were (`header_basis: "none"`, which the engine still refuses). A header printed again at the top of a continuation page is recorded in `parts[n]["repeated_header"]` and never becomes data; a continuation with no header carries on the same columns (`infer_header_row`, `repeats_header` in `infra/parsing/table_context.py`).
- **Context attachment.** Unit declarations are copied onto the table they scope as `table["preamble"]` items marked `declaration: true` with `basis` (`heading`, `paragraph`, `caption`, `footnote`, `note`), the source block and the page; units reported as, for example, "preceding heading (#/texts/2)". Boundaries: the nearest heading before the table plus at most four blocks between it and the table; never across another table or a heading; a statement binds to the first table that follows it; only sentences that declare units count (amounts such as "net profit of US$412 million" and "overhead of 12%" do not); a declaration directly after a table is attached to neither neighbour and listed in `context_ambiguities` of both unless it starts like a note ("Note:", "Source:", "*", "(a)"), which belongs to the table above; Docling captions and footnotes bind to their own table. Declarations that disagree are all attached and surface as the `conflict` unit status (the engine refuses the calculation with `incompatible_units`).
- **Engine.** A table marked `context_scope: "structure"` reads those declarations and not the older "text above the table" lines (which can cross the previous table). Lookups and aggregates over such a table now carry `unit_info` on every operand and a note naming the stated source, whether or not `table_unit_provenance` is set. A numbered period in a column name ("Year 1", "Week 12") is no longer read as a unit. Unknown units stay unknown: sharing a table never gives a unit.
- **Rebuilding.** `BUILDER_VERSION` is `4`. `docket doctor` shows "Document structure: WARN" with a count when stored records were built earlier, and `docket structure-rebuild [--limit N]` rebuilds them from the stored originals without a model. Records are never rewritten on their own.
- **Limits.** Year-only header rows ("2023 | 2024") cannot be told from data by type contrast and are not promoted. A unit stated only in a section above the nearest heading, or in prose more than four blocks above the table, is not inherited. Multi-row headers are not read.
