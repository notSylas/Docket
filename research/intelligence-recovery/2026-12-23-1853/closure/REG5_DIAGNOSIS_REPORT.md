# Regression 5 diagnosis (frozen ffe052e, 27/36 strict, 1 new confident wrong)

Evidence: `regression43_final5/PER_CASE.md` and `raw/*.json` (worker responses with `diagnostic_trace`). No model generation was made
for this work (ledger still 703 lines); every test uses invented fixtures and scripted stubs.

## 1. MX05 (confident wrong, status complete): fixed

Trace: route `table`, chosen table `st_3a63...` (Table 2, "Like-for-like sales growth by store"), operands = the ranking cell
`Growth = -2.3%` (role `ranked`) and the label cell `Store = Derby` (role `value`); requirements "every requested value was read"
and "period 2024 covered" both satisfied; status complete. The full-year sales figure sits in another table ("Sales by store")
and was never read. The planner put the row-label column in `columns` of `extremum_lookup`, so the "requested value" was the store's
name, and the answer restated the ranking value.

Causes: (a) the prompt contract did not say what `columns` must hold; (b) neither the engine nor `check_plan` refused an output
column that is the label column or that has nothing to do with the measure the question names; (c) the "requested value was read"
requirement is satisfied by any operand, including the label.

Fix (general, no id/document/value special cases):
- `tables/engine.py::_extremum_lookup`: an output column that is the table's label column is refused (`plan_mismatch`).
- `tables/question.py::check_extremum_output` (called from `_check_plan`): same label rule, plus when the question phrases the measure
  as "the <measure> of the <row> with ..." its words must appear in an output column's heading or the table's caption, otherwise the
  figure asked for is not among what the plan returns and the plan is refused. The caption leniency is deliberate (fewer false
  refusals) and is the weak side of this gate.
- `prompts/query.py`: the contract now says `columns` names the column holding the asked figure, never the label column and never
  `by`, and `{"operation":"none"}` when the table has no such column.
Outcome for the MX05 shape: refusal (the answer needs a join across two tables, which `extremum_lookup` does not do) instead of a
confident wrong answer. It does NOT produce the correct sales figure; that is a cross-table capability that does not exist.
Tests (`tests/unit/ingestion/test_extremum_lookup.py`): label-only output refused by engine and plan check, end to end through the
scripted planner not answered, measure missing from the returned columns refused, and the mutation pair where the measure is in the
returned column passes and returns the right row's figure.

## 2. TV04 (refusal in reg 5): legitimate rejection; cosmetic bug fixed

Trace `decision.violation_codes`: `cell_unbound`, `version_role_mismatch` (x3). Details: "310 is printed only in the newer version and
208 only in the older, yet the change runs from 310 to 208", "310 is labelled old but printed only in the new version", "208 is
labelled new but printed only in the old version". The draft answer therefore wrote the change from 310 (old) to 208 (new): the same
reversed-roles answer that regression 3 produced and graded wrong_confident (original 208, revised 310, +102). The direction/role
verifier did its job; regression 4 passed because the model happened to answer correctly. Not a false positive; left as is.
Gaps: `cell_unbound: 1000` (a "1000" figure in a row the question does not name) cannot be explained without the draft text, which
the trace does not keep; it did not decide the outcome.
Only change: figures ending in zero were printed in violation details as `3.1E+2` (`Decimal.normalize`); `direction._val` now keeps
plain integers. Verdicts unchanged. Test: `test_round_figures_are_reported_plainly_...` (wrong-roles answer still rejected, correct
twin accepted).

## 3. MX10 (partial) and MT10 (share withheld, empty `$$ $$`)

MX10: value 18,552,000 correct, derivation verified, no violations. The only downgrade is `completeness: incomplete` for
`compensation_bands_2025.docx` (the headcount document is complete). The completeness check owes a sentence of that document; the
regression 4 answer happened to restate it (it mentioned the Grade 5+ bonus), the regression 5 answer did not. The trace records only
the status, not the owed sentence, and the corpus text is off limits, so I could not tell whether the owed sentence is relevant to the
question. Conservative downgrade of a correct answer; left unchanged. Gap: record the owed sentences in the diagnostic trace.

MT10: the answer ended with two bare `$$` lines. Cause of the empty block (certain): `normalize_latex` ran after the audit and
enforcement; the audit and `enforcement.withhold` worked on the raw text, removed the formula line as a claim carrying an unsupported
figure, and returned its own text, which replaced the normalised answer, so the delimiters survived. Why the formula line was judged
unsupported is NOT determinable (the draft is not stored); I could not reproduce it with plausible formulas (`\frac{65.0}{664.3}
\times 100 = 9.78\%` and variants are accepted by the verifier before and after normalisation). A wrongly rounded or invented figure
would be rejected legitimately.
Fix:
- `query/service.py`: LaTeX is normalised BEFORE the audit and the enforcement read the answer (for non-table answers), so the verifier
  sees the line the reader gets and the withheld text never contains delimiters.
- `query/latex.py`: display math is now one plain line; `\[ .. \]` and `\( .. \)` are handled (as `$$ .. $$` and `$ .. $` were);
  `\dfrac`/`\tfrac`, `\left`/`\right` sizing, `\boxed{}` and escaped `\%` `\$` are handled; currency and citation tags untouched.
- `query/enforcement.py`: defence in depth, a math block left empty after withholding is removed.
Tests: `tests/unit/test_math_blocks.py` (four delimiter forms, currency/citation safety, supported formula passes the audit,
withheld formula leaves no block with and without prior normalisation).

## 4. PI06 (partial, note quoting the order)

Unchanged and not investigated beyond the per-case table (partial in regs 1-3 and 5, control_failed_refusal in reg 4).

## Gaps
- MX05 now refuses; answering it needs cross-table joins.
- The reg 5 drafts for TV04 (the `1000` figure) and MT10 (the figure that was withheld) are not stored; consider keeping the draft
  answer in the diagnostic trace when a claim is withheld.
- MX10's owed sentence is not in the trace.
- No live re-run was made (no generations authorised); the fixes are verified only against invented fixtures and scripted stubs.
