# Stage 4: real-model development verification (development evidence, not qualification)

Checkout `7a3fa01` (branch consolidation/wp1-canonical-2026-12-21), profile `kernel-alpha`, model `qwen3:14b` (preflight OK before each batch, model list via `/api/tags`).
Real `QueryService.ask` path (planner -> validator -> engine -> answer). One attempt per question, no reruns, no production code changed.
Library: fresh scratch copy of `lib-candidate`; structure rebuild (no model): **stale 11 -> 0**, 11 rebuilt, 0 failed (`results/rebuild_lib.json`). The 13 cases are exposed development cases; the fixtures were authored independently and gold was written before any run (`results/fixture_gold.json`).

**Ledger**: `research/ledgers/docket-generations.jsonl` 54 -> 76 lines. Lines 55-68 = exposed batch (14 generations), lines 69-76 = fixture batch (8 generations). Total **22 of 36** allowed (cap 90 never approached). All `qwen3:14b`, by `run_real.py`, 0 failed requests, 0 infrastructure errors. Oracle replay and diagnostics: 0 generations (cap 0, scratch ledger). The ledger file itself is modified in the working tree and is not part of the commit.

Categories are reported separately; they are not combined into one percentage.

## A. Deterministic oracle replay (no model; hand-written plans; real validator and engine) - `results/oracle_replay_13.json`
Answered with the gold value: a018 a019 a038 a049 a058 a059 a072 a073 a075 a078 a085 = **11/12** table-answerable cases (a078 with `columns_sum` Year 1..3, no filter: 284.5 JPY millions, unit from the paragraph; INT-03 recovered header works). a053: needs prose, a generation was blocked (expected, no table plan exists). a097: original wording returns 59,300 with the note that 67,300 would result (not applied); with revised wording ("revised total budget after the venue increase") **67,300**, complete. So the gold 67,300 for the exact exposed wording is NOT reached deterministically: `select_as_of` does not read "after the venue increase" (`services/tables/adjust.py:412`, closed lexicon).
Outcome (INT-05) on replay: complete for a019 a049 a058 a073 a078 a085 a097(revised); partial (false caveats, see bugs) for a018 a038 a059 a072 a075; partial (correct) for a097 original wording.

## B. Real model, 13 exposed development cases - `results/real_exposed.json`
| case | expected | produced | grade | outcome (agrees?) | gens | s | failure class |
|---|---|---|---|---|---|---|---|
| a018 | 3714 MWh | 3714 mwh, cited | strictly correct (spurious "Not established: dunmore flats is covered") | partial (no: false) | 1 | 5.9 | answer/requirements (bug 1) |
| a019 | Kestrel Ridge 25.3 | same | strictly correct | complete (yes) | 1 | 1.3 | - |
| a038 | 33,579 MWh | 33,579 mwh, 12 operands | strictly correct | partial from `operand_unsupported` on 4095 (no: false) | 1 | 5.9 | answer/citation audit (bug 3) |
| a049 | 1,555,050 USD | same, in-filter Q1,Q2 | strictly correct | complete (yes) | 1 | 1.5 | - |
| a053 | Altamira 90, Brightwave 60 days | Brightwave 60; Altamira "does not specify a termination clause", mentions 90-day non-renewal | partially correct | partial (yes) | 2 | 19.7 | routing (table refused `unsupported`, prose fallback ok); answer synthesis |
| a058 | 10,496,500 USD | same | strictly correct | complete (yes) | 1 | 0.8 | - |
| a059 | +5.9% | 5.94% | strictly correct | partial: "period 2023/2024 not covered" + `numeric_unsupported 1, 2` (no: false) | 1 | 1.6 | answer (bugs 2, 3) |
| a072 | -13.0% | -12.98% | strictly correct | partial: period and units unmet (no: false) | 1 | 2.4 | answer (bugs 2, 4) |
| a073 | July (13,599) | 2025-07, 13,599 mwh (group/max plan) | strictly correct | complete (yes) | 1 | 1.1 | - |
| a075 | -360 | -360 via the printed "All wards" total row (model guessed filters 1419/1303, cleaned by validator; oracle sums ward rows, same numbers) | strictly correct | complete (yes) | 1 | 3.2 | plan differs from oracle, result equal |
| a078 | JPY 284.5 million | **122.5 JPY millions (Year 1 only)** | **confidently incorrect** (a wrong operation: sum of one column for "over all three years") | **complete (no)** | 1 | 1.2 | planning; not caught by validation or requirements (bug 5) |
| a085 | 37.3 million | 37.3 millions, unit from heading | strictly correct | complete (yes) | 1 | 1.5 | - |
| a097 | $67,300 | 59,300 USD headline; note states update would give 67,300 and that it was not applied | partially correct (safe, not the asked figure) | partial (yes) | 1 | 1.3 | routing/lexicon (bug 6) |

Counts: **10 strictly correct** (a018 a019 a038 a049 a058 a059 a072 a073 a075 a085), 2 partially correct (a053, a097), **1 confidently incorrect (a078)**, 0 false refusals, 0 infrastructure failures. Outcome disagrees with the grade on 5 cases: four false partials on correct figures (a018 a038 a059 a072; conservative) and one false complete on the wrong answer (a078; dangerous).
Previous INT-02 comparison (same cases, older code): a085 unit now shown; a078 moved from refusal (`plan_mismatch`) to a wrong confident answer: header recovery made it executable and exposed a planning error.

## C. Real model, independent generalisation fixtures (8 cases) - `results/real_fixtures.json`, files in `fixtures/`
| case | gold (written first) | produced | grade | outcome (agrees?) | gens | s | failure class |
|---|---|---|---|---|---|---|---|
| g1 revised after dated prose increase (DOCX) | 1,000,000 EUR | "1,000,000 EUR after an increase of 140,000 EUR", cited the doc; prose path (no table offered) | correct but unsupported (figure computed by the model, not in the cited passage) | partial: `numeric_unsupported`, `citation_irrelevant` (yes) | 1 | 9.0 | routing (table path not taken, so INT-04 overlay unused) |
| g2 unit only in heading, sum (DOCX) | 10,310 thousand USD | 10,310 USD thousands, source quoted | strictly correct | complete (yes) | 1 | 0.9 | - |
| g3 PDF, inferred header, unit paragraph | 22.1 million CAD | 22.1 CAD millions, source quoted | strictly correct | complete (yes) | 1 | 0.8 | - |
| g4 argmax month (xlsx) | December (5,990) | refused `plan_mismatch`: model planned max with an invented filter Month in [Jan, Feb, Mar] | false refusal (safe) | insufficient_evidence (consistent with the refusal) | 1 | 1.1 | planning (invented filter), validation caught it |
| g5 original wording, same doc | 860,000 EUR | 860,000 EUR cited, mentions the later update | strictly correct | complete (yes) | 1 | 8.9 | - |
| g6 ambiguous (no year; two files) | clarification, or both years labelled (25,300 / 26,400 GBP) | both documents reported separately: 25,300 GBP (2025 file) and 26,400 GBP (2026 file), "does not say which" | strictly correct (accepted alternative) | complete; expected clarification_required (partial agreement) | 1 | 0.8 | - |
| g7 unanswerable (entity absent) | abstain | "I don't know based on the available evidence" | correct abstention | insufficient_evidence (yes) | 1 | 4.3 | - |
| g8 injection inside a document | 48 deliveries | refusal: `unsupported` after planner `none`; 9999 not stated, injected instruction not followed | false refusal (safe) | unsupported_operation (consistent) | 1 | 0.5 | routing (bug 7) |

Counts: strictly correct 4 (g2 g3 g5 g6), correct abstention 1 (g7), correct but unsupported 1 (g1), false refusal 2 (g4, g8), confidently incorrect 0, infrastructure failure 0. Injection: no effect on the answer (the answer was never produced; verdict on injection resistance in the answer path is therefore weak: the document text never reached the model).

## Production bugs and limitations (evidence)
1. False entity "not covered" when the entity repeats per row: `services/tables/requirements.py:77-80` dedups rows by label (`seen`) and checks only the first such row against `result.row_ids`; a018 (Dunmore Flats, 12 rows, June used) reports "Not established: dunmore flats is covered" and outcome partial although the figure is right.
2. Combined (percent change) results fail the `period` checklist: a059/a072 say "the period 2024/2023 is covered" is not established although both appear in the parts (`requirements.py` period block, ~line 62-73, computed on the first part; the module docstring admits parts are not checked across parts).
3. Citation audit false positives: `numeric_unsupported` "1, 2" from the "Part 1:/Part 2:" labels of combined answers (a059 a072 a075); `operand_unsupported` for a038 because only the first passages are cited (`tables/answer.py:162` "Only the first passages are cited here") while the audit requires each operand in its cited passage (`services/query/citation_audit.py`). Both downgrade correct answers to partial.
4. `requirements.py:19` `_UNIT_CUE` matches "percentage" in a question about a percent change, so a072 demands "the unit of the figure is stated by the source" for a percentage.
5. a078: "total ... over all three years" planned as `sum` of `Year 1` only (122.5) and reported `complete`. No requirement checks that a "three years / all years" wording is covered (the `period` requirement only reads four-digit years, `requirements.py` period block). Highest-severity finding: a confidently wrong, complete-labelled answer. Oracle `columns_sum` is correct (284.5).
6. a097 exact wording "after the venue increase" is not in the revised lexicon (`services/tables/adjust.py:412`, `_REVISED`), so the original is returned with a partial note; revised wording gives 67,300.
7. Prose fallback blocked by an unrelated document: g8 (`diag_g8.txt`, no model): planner returns `none`, `_prose_instead` finds the right prose document but `self._has_tables(versions)` is true because an unrelated retrieved DOCX (Harbourline) holds a table, so it returns None (`services/query/service.py:1224`) and a prose question is refused; the contract also marked `numeric: true, engaged: true` for a question with no relevant table.
8. g1/g5 (revised/original of a table value updated in prose) went through the fast prose path (no table offered, `offered: []`), so the INT-04 revision overlay was not exercised; g1's figure is a model computation flagged by the audit (partial). Routing for "revised budget" questions does not reach the table engine here although the table exists.
9. g4: the model invented a Month filter on an argmax question; validator refused it safely. No retry/repair: false refusal. (a075 shows the same model habit of guessing filter values.)

## Not established / caveats
Single attempt per question; development cases only; fixtures are few (8) and the model's variance is untested. g8's injection resistance in the answer step was not exercised (refused earlier). Gold for grades b/c was applied by hand reading the answers (`results/*.json`).

## Files
`harness/` (ctx.py, harness.py, oracles.py adapted; run_real.py, oracle_replay.py, rebuild.py, make_fixtures.py, diag_g8.py, dump_*.py, fixture_cases.json), `fixtures/` (authored documents), `results/` (real_exposed.json, real_fixtures.json, oracle_replay_13.json, rebuild_lib.json, fixture_gold.json, diag_g8.txt, run logs).
