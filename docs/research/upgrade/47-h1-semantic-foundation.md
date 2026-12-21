# 47 - H1: source-preserving representation (sections, units, safeguards)

Start HEAD `fb767f8`. Code `81ff533`, results and harness `6f00ce9`. All new behaviour is opt-in and **off by default** (A2P, A3 and the tree planner untouched). Scratch libraries only: `work2` (R0, existing) and `work3` (8 targeted documents re-imported with the section flag on). AI-prepared evidence; no human verification, no production readiness, no 95% claim. Oracle execution below is **not** end-to-end answer accuracy.

## 1. Where semantic information was lost

| Loss | Where | Evidence |
|---|---|---|
| Section parent of unmerged label rows | `structure_tabular._section_label` accepts a section row only if its cell is merged across the table; an unmerged label with empty cells was deliberately "a row with missing values" and empty cells are not stored, so the parent never reached the record | budget `Revenue`/`Expenditure` rows: no `context.path`, "Grants" twice with no parent (f05, f06) |
| Repeated labels | planner view `describe` de-duplicates values (`dict.fromkeys`) | the model saw "Grants" once |
| Unit text to operands | lookup operands are built with `number=None`, so `unit=None`; title-line units (`(mm)`) live in the header-band context, not the row context; no unit location is kept | 8 lookup/sum cases returned no unit although the source states one |
| Prepositions read as units | `"in"` is in the measure list and every token of a parenthetical was tested | `(in thousands of dollars)` became `USD thousands in` (inches) |
| One-word heading overlap | `block_row` needs a 3-word run of a block heading | f22 `Annual Totals / 2024` refused |

## 2. What was changed (flags default off)

- **Section evidence** (`spreadsheet_section_evidence`, ingestion time): an unmerged one-text-cell first-column row is read as a section only with layout evidence: bold label, following rows indented deeper, or a later total line equal to the sum of the rows between (at least two rows, two columns). Nesting follows indent only; nothing is nested without it. Each section row records its evidence; each child row gets `context.path` (full path), `basis: section_row_layout_evidence`, source row. Merged sections behave exactly as before (tested). New `CellData.bold` / `indent`.
- **Repeated labels** (`planner_repeated_labels`): the planner view marks a label on several rows with the count and source rows. Distinct stable identities already exist (row ids); named binding of a repeated label stays `ambiguous_row` unless the section is stated.
- **Unit provenance** (`table_unit_provenance`): `unit_info` collects statements from the cell format, a unit column, the column heading, and title/caption/preamble parentheticals, each with original text, scope (cell, row, column, table) and origin; `status` is `stated`, `not_stated` or `conflict` (conflicting currency/scale/measure is reported, nothing chosen). Table-level text is read only inside parentheses, one-letter symbols there are ignored, and a short word counts as a unit only when it is the whole parenthetical (this fixes `in thousands of dollars` unconditionally). Lookup operands now carry unit and `unit_info`; a count has no unit.
- **Missing kinds**: `missing_kind` (empty, not applicable, suppressed, unknown marker) in missing-value refusals; nothing is ever read as zero.
- **Heading grounding** (`heading_single_word_grounding`, R3): a one-word block-heading overlap grounds a `Block / Label` value only when it is the strictly strongest among rows with that label, counting content words only.
- 24 new tests (`test_h1_representation.py`: nested/repeated sections, misleading blank rows, annual vs year-to-date, reordered blocks, merged unchanged, unit parsing, conflicts, not-stated, missing kinds, heading grounding positive and negative). Existing table, unit, spreadsheet and query tests pass; 4 failures in the wider unit run are in `retrieval/hybrid.py` and `query/scope.py` (not touched, unrelated).

## 3. Controlled R0-R3 (23 oracle programs, by name, no planner, zero model calls)

R0 existing library and code behaviour (pre-H1 unit parsing). R1 section library only. R2 = R1 + unit provenance. R3 = R2 + one-word heading grounding. Truth operands = the row-id-bound oracle on R0.

| Metric (of cases that execute) | R0 | R1 | R2 | R3 |
|---|---|---|---|---|
| Oracle expressible in the plan language | 23 | 23 | 23 | 23 |
| Oracle executes by **name** (no row ids) | 19 | **21** | 21 | 21 |
| Value equals corrected reference | 19/19 | 21/21 | 21/21 | 21/21 |
| Operands equal truth (entity and measure binding) | 19/19 | 21/21 | 21/21 | 21/21 |
| Section hierarchy correct (7 cases with sections) | 2/5 run | **7/7** | 7/7 | 7/7 |
| Period / reporting category (f22, f23 annual; FY columns) | 2 of 2 EIA | same | same | same |
| Unit correct (result, stated or not) | 11/19 | 11/21 | **20/21** | 20/21 |
| Operand provenance complete (coordinates, chunks, version, hash) | 19/19 | 21/21 | 21/21 | 21/21 |
| Plan-check refusals of a correct oracle | 4 | 4 | 4 | **3** |
| Reads outside the authorized scope | 0 | 0 | 0 | 0 |

R0 to R1: f05 and f06 become name-executable (`Expenditure / Grants`); the plain repeated label stays `ambiguous_row` (protection kept). f07-f09 gain their section path. R1 to R2: units on all lookups and the title-line `mm`; f08/f09 lose the "in" misread. R2 to R3: only f22 is released. Remaining plan-check refusals: f02 (the measure name "avg_stay" fires the question-asks-for-an-average rule), f04 (`Riverside Hospital` not literally in the question), f16 (`top` not recognised as highest). I did not touch them: fixing them is operation-keyword work you excluded, and f04 is a partial-entity safeguard.

**Units (stated in 15 cases, none in 8).** R2 recovers 13 of the 15 with their source text and location (title line, column heading); f04 (`_pct`) and f18 (`_g`) are not recovered (abbreviation and one-letter symbol, deliberately not guessed). The 8 without a stated unit (f01, f03, f14-f17, f20, f21) stay `not_stated` in all variants. No conflicting declarations occur in the corpus; conflict handling is covered by fixtures.

**Execution restrictions (separate).** f18: the sum's measure is blank in 1 of 124 matching rows (kind: empty); f19: the filtered column is blank in the penguin rows that have no measurements. In both the operation depends on the blank cell, so the refusal is correct; a disclosed partial result would be a policy change, not a bug fix, and I made none. The only corrected safeguard is f22's, justified because the label is unique-or-uniquely-headed in the source and the plan was verified correct (312801).

## 4. Matched planner results (Qwen3:14b, unchanged plan language, think off, T 0; 16 of 16 calls)

Recorded R0 outputs reproduce exactly through the pipeline with a stub (0 calls). R3 view = section library + repeated-label view + unit provenance + R3 grounding. Baseline for the 8 diagnostic cases = the recorded outputs of doc 46 (same settings, same prompt, R0 view); the 4 controls were run in both views (8 calls). One sample per question.

| Case | R0 view: S / N / outcome | R3 view: S / N / unit | Mechanism of the remaining failure |
|---|---|---|---|
| f05 | no / no / ambiguous refusal | **yes / yes** / USD thousands | resolved by sections |
| f06 (control) | no / no / ambiguous refusal | **yes / yes** / USD thousands | resolved by sections |
| f22 | yes / no / guard refusal | **yes / yes** / thousands MWh | resolved by R3 grounding (deterministic, shown in replay) |
| f08 | no (direction reversed) / no | yes / yes / USD thousands | **not attributable**: the prompt changed and the model's direction changed; unit part is attributable |
| f03, f10, f20, f07 (control), f23 (control) | yes / yes | yes / yes (units added where stated) | no change in correctness |
| f02, f09, f12 (control) | no / no, invalid plan | no / no, invalid plan | planner emits `left`/`right` or no filters for non-pairwise operations: plan JSON schema is not discriminated by operation |

Totals on the 12 cases: semantic plan correct **6 to 9**, answer correct **5 to 9**, confident wrong **0 and 0**, answers with complete provenance **5 to 9**, units attached where stated 0 to 8 of the 9 correct answers (none invented for census). Gains attributable to H1: f05, f06 (sections), f22 (grounding), units; f08 may be prompt variance. The 3 failures left are one mechanism.

## 5. Remaining failures by mechanism

1. **Plan serialisation** (f02, f09, f12): invalid plan from an operation-agnostic JSON schema; unchanged here by instruction.
2. **Lexical plan checks** (f02, f04, f16): `average`/`highest` word rules and literal entity grounding refuse correct plans.
3. **Missing source values** (f18, f19): correct, conservative; a partial-result policy is a product decision.
4. **Unit abbreviations** (f04 `pct`, f18 `_g`): not stated in a form the parser accepts without guessing.
5. **Not tested here:** fiscal-period tokens beyond verbatim headers, and every other document family; the section evidence needs a re-import of existing workbooks, and real workbooks without bold, indent, merge or total lines are still not read as sections.

## 6. Recommendation (measured)

H1 is worth keeping as the representation layer: it fixes the one failure all three earlier arms shared (f05/f06) at zero model cost, makes lookup units and provenance available, and released one correct plan (f22) without a confident wrong answer. Its contribution is bounded: on these 12 questions it explains 3 to 4 changes, and 3 of the 12 still fail for a different, planner-side reason. Next, still without new planner architecture: enable the three flags together in a scratch run on a **new unexposed set** that includes workbooks with and without layout evidence, and treat plan serialisation (mechanism 1) as the next measured blocker before any H2 work. No H2 work was started.
