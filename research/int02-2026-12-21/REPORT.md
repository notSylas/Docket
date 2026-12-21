# INT-02 — Structured Reasoning and Constrained Planning (baseline a4d2244)

## 1. Production changes (one pipeline, no new flags)
All in `services/document-worker/src/docket/`:
- **Plan IR** (`services/tables/plan.py`): two typed operations added to the existing union, so the model schema derives from it automatically — `group` (aggregate per group; `pick` all/max/min gives argmax/argmin; filters allowed) and `columns_sum` (sum of ≥2 columns over selected rows).
- **Engine** (`engine.py`): `_group`, `_columns_sum`, `_reduce`; Decimal only; every row/cell is an operand; one common unit (percent sums refused); missing values refuse; ties are named; `groups` are in the calculation record. `in` filters on these two operations take every row carrying a listed label (a month printed once per site); a label matching nothing still refuses.
- **DOCX**: the engine no longer refuses `.docx`; DOCX tables use the workbook row/passage checks, and `integrity.structure_problem` has a DOCX branch (refuses a twin table with identical headings or a cell-less row) instead of the PDF page-position logic.
- **Planning contract** (`services/tables/query.py`, `plan_schema.py`, `prompts/query.py`):
  1. operations offered to the model are restricted by the question's own intent — a highest/lowest question gets max/min/row_max/row_min/group/difference/compare (no lookup/filter/sum), enforced in the decoder schema;
  2. tables whose period column establishes one year that the question's year excludes are not offered while another table remains (no cross-file combine over a 2023 file for a 2024 question);
  3. a row name written against a figure column that never holds it is moved to the row-name column when the row-name column prints it exactly (`rebind_row_filters`, now under `table_period_binding` too);
  4. a side of a difference that filters on the column it reads by a value the question never states (a figure copied out of the table) has that guess dropped and recorded (`question._normalize_sides`);
  5. a change "from/between A and B" is B minus A: sides are ordered by the question's words and the swap is recorded (`orient_change`), with `check_change_direction` as the safeguard;
  6. prompt: `group`/`columns_sum` forms, "never lookup for a highest", row-name rule, "Q1 plus Q2 is one sum".
- **Safeguards**: machine-readable `answer_status` (`complete` | `partial`) on table records (partial when a requested combination was not computed, with the existing `combination_computed:false`); **same-table unit sharing now requires compatible measures** (`combine.measures_compatible`: same column, or columns differing only by period tokens) — this reverses the INT-01B shortcut; the older "no table engaged" prose route now also refuses when the question asks for a calculated figure and the documents hold tables (a078 cannot bypass the contract); a097's limitation, authorization-before-content, terminal cancellation/generation/infrastructure errors, and the LIMITATION/FALLBACK split are unchanged.

## 2. Operation vocabulary
lookup, filter, sum, average, min, max, count, row_sum/average/min/max, difference, compare, **group**, **columns_sum**, combine (difference, ratio, percent_of, compare, report, sum, percent_change).

## 3. Deterministic results
- Full suite: **4853 passed, 27 skipped** (was 4824); new `tests/unit/ingestion/test_int02_engine.py` (26 tests: group max/min/all/count/tie/filters/operands, wrong or missing group column, text measure, columns_sum with missing value/one column/mixed units, DOCX execution and twin-table refusal, intent-restricted schema, filter rebinding, year-conflict candidates, change direction and orientation, side-guess cleaning, unauthorized version refused); INT-01B tests updated for measure-compatible unit sharing (+2 new).
- 13-case oracle replay (`results/oracle_replay_13.json`, kernel-alpha profile): a018 a019 a038 a049 a058 a059 a072 a073 a075 a085 answer from the table; a078 refuses (`plan_mismatch`); a097 refuses (`unsupported`); a053 needs a generation (unchanged).
- Adversarial mutations covered by unit tests: wrong aggregation, wrong grouping column, wrong entity/column, missing operands, incompatible measures and units, tied winners, unauthorized evidence (empty version list), reversed change, guessed figures.

## 4. Real-model results (Qwen3:14b, kernel-alpha path, canonical ledger 40 → 54 lines = **14 generations**, cap 56, preflight OK each run, no retries, no infrastructure errors)
| case | result | vs gold |
|---|---|---|
| a019 highest capacity factor Aug 2025 | planned `max` (was lookup); Kestrel Ridge 25.3 | correct |
| a049 Americas H1 2024 | one `sum` with `in` (Q1,Q2) on the 2024 file only (was cross-file combine); 1,555,050 | correct |
| a073 most energy month | model wrote `group`/max; 2025-07, 13,599 MWh | correct |
| a085 DOCX passengers | sum over DOCX table; 37.3 | correct value; unit "million" not shown (heading outside the table) |
| a058, a072 | sum 10,496,500; −12.98 % change | correct |
| a075 Q1→Q4 change | run 1: refused (guessed `1419` filter); run 2: refused on direction; run 3 after side-guess cleaning + orientation: **−360** | correct |
| probes: least-energy month; top site 2025 | 2025-03 / Dunmore Flats 42,558 (checked independently) | correct (first probe attempt refused safely before the `in`-filter fix) |

Strict count on the 13 exposed cases: correct a018* a019 a038* a049 a058 a059* a072 a073 a075 a085 (units caveat) — *a018/a038/a059 verified by oracle replay and earlier real runs, not re-generated this round; a053, a078, a097 remain unanswered/safe-limited. These are exposed development cases; this is **not** a qualification or release statement.

## 5. Remaining limitations
- a078: PDF header row is read as data ("Column 1…4"), unit only in chunk text — a representation problem, still refused.
- a097: mixed table+prose evidence not supported (safe limitation kept). a053 needs a prose generation.
- DOCX units stated in headings outside the table are not applied ("no stated unit"); merged-cell and nested-header DOCX shapes rely on the parser's grid.
- Orientation and year filtering use the question's words only; when words are unclear nothing is asserted (the old validators still apply).
- Single run per case; model variance (e.g. a075's guessed filter) is mitigated by validators, not eliminated.

Harness copies: `harness/`. Status: committed locally, not pushed.
