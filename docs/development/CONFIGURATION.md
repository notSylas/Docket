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

## INT-04 notes
Mixed table-and-prose reasoning: a table holds the original figures and a paragraph of the same document states an update. No new setting; the behaviour is structural and always on (it only adds notes and a revised reading when the question asks for one).

- **Adjustment record** (`services/tables/adjust.py`, `Adjustment`, JSON-serialisable): `kind` (`increase`, `decrease`, `replace`, `percent_increase`, `percent_decrease`, `exclude`), `target_text`, bound `row_id`/`row_label` and `column_id`/`column`, `amount` (Decimal text as stated) with `currency` and `scale`, `evidence` (version id, block id, source ref, page, passages, the verbatim clause), `recency` (a leading label such as "Update, 14 October" kept verbatim, `before_table`/`after_table`, block order), `status` (`applied`, `not_applicable`, `ambiguous`) and `reason`.
- **Closed grammar** (English): `raised/increased/rose/grew/up ... by AMOUNT`, `cut/reduced/decreased/lowered/fell/down ... by AMOUNT` (`by N%` gives the percent kinds), `revised/changed/updated/... to AMOUNT` and `is now AMOUNT` (replace), `added AMOUNT to X`, `removed AMOUNT from X`, `X was removed/cancelled/dropped/excluded` (the line counts as zero). AMOUNT is a number with optional currency symbol or code, scale word (thousand, million, billion, k, m, bn) and percent sign, or a number word from zero to twenty and the tens. Nothing else is arithmetic. Not adjustments: a number without a revision verb ("capped at 240"), "unchanged", clauses with a modal, condition, plan or past-period comparison ("would", "if", "proposed", "last year", "compared with", "in 2024"). A before-table clause that says the table already includes it is recorded `not_applicable`.
- **Where it reads**: paragraph and list-item blocks of the same document, up to 8 blocks each way from the table, never across another table, never across a heading above the table, at most one heading below it; a block nearer to another table belongs to that table.
- **Binding rule**: the subject words (text before the verb after the last comma/colon/"and", plus the words between the verb and `by`/`to`; stop words and plural endings dropped). Tier 1: every word of a row label is among them, the rows with the most label words win. Tier 2, only if tier 1 found none: every subject word is among a row label's words. Exactly one row binds; several is `ambiguous`; none is no adjustment. Column: the table's only numeric column, else the one whose heading words all appear in the clause, else `ambiguous`.
- **Units**: a stated currency must equal the table's resolved currency (an unstated table currency refuses it); a bare amount inherits the table's unit; scale words are converted to the table's scale; an unknown scale, a percentage table or a currency mismatch is not applied and is listed in the result notes (answer_status `partial` unless the question asked for the original).
- **Selecting original or revised**: `select_as_of(question)`, a closed lexicon: revised, updated, amended, restated, corrected, now, new, current, latest, "after the update" give `revised`; original, approved, initial, budgeted, as drafted, "before the update" give `original`; neither (or both) is `None`. Passed as `as_of=` to `TableEngine.execute` by the table query paths (`run` and combine). With `None` or `original` the printed value is returned; with `None` the result carries "a later update ... was not applied" and `answer_status` is `partial`, never silently revised. Callers that do not pass `as_of` (bound execution, analytical context, row scan) get the same original-with-note behaviour.
- **Revised reading**: every cell read through `ctx.number` is adjusted in document order; each operand carries `adjustment` (`original_number`, `revised_number`, `steps` with kind, transformation, sentence, recency, source ref, page, passages, `applied`) and cites the update's passages; the record has `revision`; notes read "revised using '<sentence>'". A printed total row is revised only when it is verifiably the sum of all other rows of the column (exactly one total line, at least two other lines, one unit, equality); otherwise a revised read raises the limitation `unverified_revision` (answer_status `partial`) and no figure is given. A direct statement about the total row itself is applied as written.
- **Amended versus original files** (`file_version_kind` in `adjust.py`, used by `check_only_table`): when the question selects original or revised and a file name says it is the original (`original`, `initial`, `baseline`, `v1`) or amended (`amended`, `revised`, `updated`, `supersedes`, `restated`, `v2`), the matching file scores higher and the other no longer counts as an equally likely table; with no version word both stay rivals (reported separately). Replacement of the same file by new content (`SUPERSEDED` versions) was already excluded from search and is unchanged. File contents (a paragraph "this supersedes ...") and dates are not read.
- **Limits**: English grammar only; no statements spanning sentences ("the same applies to catering"), no pronoun subjects, no updates in another document, no updates to PDF layouts not parsed into blocks; several statements on one cell apply in document order (a later replace wins) without conflict detection; `filter` (row listing) shows printed cells.

## INT-05 notes
Answer outcome contract, evidence completeness and citation correctness. No new setting; every check is deterministic code (no model, no second verifier) and always on.

- **Outcome contract** (`services/outcome.py`, `AnswerOutcome`, closed): `complete`, `partial`, `clarification_required`, `insufficient_evidence`, `unsupported_operation`, `authorization_failure`, `cancelled`, `infrastructure_failure`. `classify(result)` is the only mapping from engine state: table `answer_status`/refusal codes (`unauthorized` is authorization; `ambiguous_*` is clarification; `unsupported`, `incompatible_units`, `too_large` are unsupported operation; other limitations are insufficient evidence), abstention reasons (`PERMISSION_CHANGED` authorization, `VERIFIER_UNAVAILABLE` infrastructure), `ambiguity`, multi-document `completeness`, the requirement checklist and the citation audit. A numeric request that the table engine did not perform (`fallback`/`limitation` with `contract.numeric`) and then answered by prose is `partial`, never `complete`. A refusal (`abstained`) is never `complete`. `for_error` maps a cancelled or failed question to `cancelled`/`infrastructure_failure`; `is_answered` is true only for `complete`/`partial`; `allows_fallback` is false after cancellation, infrastructure and authorization failures (the table path already re-raises `InferenceError`).
- **Plumbing**: worker `query.ask` returns `answer_outcome` plus closed-code `unmet_requirements` and `citation_violations` (`services/status.ask_metadata`; no free text). `docket-proto` `AskResult` carries the three fields and `docketd` passes them through unchanged (a cancelled task publishes no result). Evaluation: `RunRecord.answer_outcome`/`answer_checks`; `scoring.record_abstained` treats any non-answered outcome as an abstention. Desktop (`apps/desktop`): not changed; it does not yet read `answer_outcome`, so no status label is shown (deferred).
- **Requirement checklist** (`services/tables/requirements.py`, attached as `table_query["requirements"]` = list of `{kind, requirement, satisfied, evidence}`): `operands` (every requested column read; any operand at all), `operand_numbers` (arithmetic over numbers), `period` (each year the question names appears in the filters, row labels, operand columns, document/sheet name or selected cells), `entity` (a row whose label the question names is among the rows used; totals and generic words skipped; an `in` filter needs one row per name), `units` (only when the question names a unit or currency: the source must state one), `revision` (INT-04: a stated later update was applied, or the original was asked for), `direction` (a comparison question gets a relation). An unmet requirement sets `answer_status` to `partial` (`insufficient_evidence` when nothing was read) and appends "Not established: ..." to the answer. Combined results are checked per part (period/entity coverage is not checked across parts).
- **Citation audit** (`services/query/citation_audit.py`, `answer_checks`; `QueryService._audit_answer`): `citation_unauthorized` (a cited chunk's version is outside the question's authorized set, outside the scope, or no longer resolves, e.g. removed or superseded) withdraws the answer (abstention phrase, no citations, `PERMISSION_CHANGED`, outcome `authorization_failure`); `uncited_answer`; `citation_unknown` (a tag matching no cited passage); `numeric_unsupported` (a stated figure is in no operand, result, question, compute record or cited passage); `operand_unsupported` (an operand's printed value is absent from the passage cited for it); `citation_irrelevant` (the passage cited by a sentence lacks a figure or capitalised/quoted name of that sentence; names are not checked on table answers). Figures compare as values (1,234.50 = 1234.5). Any other violation keeps the answer and makes the outcome `partial`.
- **Deterministic, therefore established**: authorization of every cited passage at answer time; that stated figures occur in the evidence the answer rests on; that table operands occur in their cited cells; that requested periods, named rows, columns, units and the revision state are present in the result.
- **Not established (semantic only, unverified)**: that the cited sentence supports the claim's meaning (a figure can be present in a passage that says something else, e.g. a prior-year column or an instruction injected into the document that spells the figure out); that a figure is attached to the right entity when several share a passage; paraphrased or spelled-out numbers ("two million"); entity names that are not capitalised; whether a period "covered" means the right column; combined-result period/entity coverage. A claim-level semantic verifier exists only in shadow mode (`claim_verification_shadow`) and is untouched.
- **Safety**: document text is data. An injected instruction cannot change `answer_outcome` or the citation list because both are computed from stored chunks and the authorized set, not from the answer's prose; a forged citation tag is `citation_unknown`; an empty authorized set rejects every citation. The residual risk is the one above: injected text that states a figure makes that figure "present".
