# Generalisation probes of the recovery mechanisms

Scope: the mechanisms added during recovery were driven by 45 exposed development cases, so the 30/36 strict result measures
regression closure, not generalisation. This pass probed each mechanism with invented tables, passages and questions in wording and
layout the development cases never used, fixed general weaknesses, and added parameterised positive and negative tests.
No model generation was made (ledger untouched), nothing is keyed to a question id, document or expected value.

Tests: `services/document-worker/tests/unit/test_generalisation_probes.py` (123 cases), Rust unit tests in
`crates/docketd/src/kernel/compare.rs` and `followup.rs`, and one integration test in `crates/docketd/tests/followup/mod.rs`.

## What was probed, what failed, what was fixed

### 1. Period scope (`tables/period_scope.py`, `tables/periods.py`, `tables/query.py`)
Failed or were unsupported: "first six months", "first 3 months", "the three months ending June", "the half year to June", "final quarter
of the year", "year ending 31 March 2025", "FY2025" (single-year label), bare "FY", months as ROWS (the row checker knew only Q1-4/H1-2 and
calendar ranges, and rejected a correct list for "first quarter", "fourth quarter", "first six months", year to date and every fiscal half),
and a range or "N months ending X" that wraps the year boundary of a one-year calendar table (e.g. "six months ending March" over Jan..Dec
silently read January to March of the same year).
Found a latent bug: "first quarter" / "first half" were marked fiscal because the word starts with "f".
Fixed: new expressions; fiscal calendar also established by "year ending/ended <date>" and by a fiscal caption with a twelve-month
"April-March" span; "FY2025" accepted only when the table itself uses that label; ascending-column-order check refuses any period that
crosses the table's year boundary; row-side list checker now uses the same grammar (and the record's fiscal start when known; an
unqualified quarter over a non-calendar fiscal year accepts either calendar, a fiscal-worded one over an unknown calendar keeps the old
whole-year-only rule); a plan that sums month columns TOGETHER with a Total/YTD/Qn/Hn column is refused (double counting).
Already correct (now pinned by tests): missing months refuse naming them, "same period last year" refuses for a one-year table, "year to
date" with no end refuses, "last N months" / "last quarter" with no anchor refuse, ambiguous Qn over a fiscal year asks.

### 2. Follow-up arithmetic (`kernel/compare.rs`, `kernel/followup.rs`)
Failed: "How much higher/lower/more/less is it?" was not recognised when it began with "how" (the QUESTION guard); "delta", "go up/down",
"by what percentage is it higher" were not changes; `is_difference` accepted any short sentence containing "difference" or "gap" even with
a subject of its own ("the difference in staffing"); measure equality used five-character prefixes so "energy" == "energetic" and
"maintain" == "maintenance"; a minus sign in a prose answer was dropped (a loss read as a gain); percentage change over a negative base was
sign-inverted; with three or more figures of one measure the two newest were silently paired.
Fixed: paraphrase sets for change and difference with a closed list of allowed other words (any other word is a subject, so it is a
question, not a follow-up); stem-based measure keys (inflections match, prefixes and identifiers such as K-05/K-06 do not); sign kept for
prose figures when every printing carries it; no percentage over a negative base (stated); three or more distinct figures of one measure
and no earlier completed comparison now ask "which two?" (distinct = period or version, so one question asked twice is one figure).
Behavioural change to flag: "what's the gap between them?" now takes the deterministic, zero-generation path with the direction stated, so
the existing integration test `document_answers_follow_ups_and_topic_return_use_recorded_actions` was updated: it previously asserted the
model-calculator answer "15200 - 14100 = 1100 INR". The new assertion checks the deterministic answer, that no model was called, and the
operand provenance. The model-state assertion that followed it was removed because no model call is made any more.

### 3. Re-attribution (`query/reattribution.py`)
Failed (attached a chunk it should not): "20,8" (European decimal read as 208), "12-208", "208/2025", "0208", "page 208", "208%" for an
absolute figure; and with two chunks printing the figure it attached whichever was retrieved first.
Fixed: a figure is "printed" only as a whole-number token (not inside a longer number, not hyphen/slash/dot-joined, not an identifier or
page/row/table number, not leading-zero), percent only matches percent, and with several candidate chunks it attaches the one sharing the
answer line's own words and attaches none on a tie.
Already correct: 2,080 / 1208 / 2 080 / 1.208 / 208.5 / 208,000 / A208 never matched.

### 4. Combined-column coverage (`tables/completeness.py`)
Failed (false coverage): a question about "energy" alone was covered by "Energy and maintenance"; any column counted as its own
sibling ("Energy plus Lighting" with no Lighting column); "Energy minus maintenance", ratio, share and "vs" columns counted as sums.
Fixed: a combined column covers a measure only when the QUESTION names every measure it combines, it joins them additively (closed list of
non-additive words and symbols), and its second measure is a real column of the table.

### 5. Range clauses (`query/range_clause.py`)
Failed: "between 5 and 8", "above/over/more than Grade 5", lowercase "grade 6" (not recognised); two conflicting covering clauses in one
sentence were reported as one (first match won); a clause scoped to another team ("in Engineering") was applied to a question about Sales.
Fixed: exclusive and between forms; lowercase labels from a closed rank-word list; every covering match counts and different ones assert
nothing; a sentence naming a capitalised scope the question does not name is not applied.

### 6. Unit declarations and dates (`tables/units.py`)
Failed: "Figures are NOT in thousands" was read as thousands; "Prices in GBP, volumes in thousands of units" applied the thousands to
the prices; "Unit: points", "Scores are in points", "Weights in kg" were not read; `read_date` refused "14-Mar-2025", "Mar 14 2025",
"2025/03/14", times, weekdays, "Sept", "14th of March", and day-first numerics that are unambiguous.
Fixed: negation returns no statement; separate subject clauses become separate statements each scoped to its subject; bare measure
sentences; date reader widened with: numeric slash/dot forms read only when one part exceeds 12 ("03/04/2025", "12/12/2025" still refused),
impossible dates (30 Feb, 29 Feb 2025) and two-digit years still refused.

## What remains (honest gaps)
* Months as rows is handled only on the VERIFICATION side (`month_list_incomplete`); no new plan operation was added that sums a column over
  month rows, and "same period last year" over a multi-year table is not resolved (refused, not wrong).
* "previous month" / "final quarter" with no anchor return no period spec, so the ordinary checks (not period scope) judge them.
* 53-week and partial-year tables are covered only through the generic missing-month refusal; no week-level calendar exists.
* Row-average widening (`tables/scope.py`) and the engine-level date difference (leap year, negative, same day) were not re-probed beyond
  the date reader; they rely on exact ordinal arithmetic and were not changed.
* Unit declarations: "EUR 000" style scale suffixes, "in millions except per share" exceptions and scales attached to a single named
  column inside a mixed sentence are still not understood (they fail safe: no statement or a conflict, never an invented unit).
* Scale words in prose follow-up figures ("1.2 million") are not parsed by `provenance::figures`; a thousand-scale vs plain mismatch is
  refused only when the extracted units differ.
* Range-clause scope check is deliberately blunt: any capitalised non-initial word in the clause sentence that the question lacks
  suppresses the clause (over-refusal, never a wrong clause).
* The three-figure rule asks once; after one completed comparison the "two newest" convention applies again.
* All checks are lexical; none was exercised against a live model or the withheld corpora.
