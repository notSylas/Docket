# R3: false-negative audit, follow-up carry-over, rendering, kernel trace

No real model or generation call was made (ledger unchanged at 417 lines). Tests and fixtures are synthetic. All 130 qualification cases are development cases; nothing here is an unseen-accuracy claim.

## 1. Downgrades of verified answers (Level C: MX02, MX10, TV04, MP10, LD07; plus MP06, TV09)

Mechanism found from the raw record and trace, and the narrow repair for each (only category-1 false negatives got direct fixes):

| item | what downgraded a correct, supported answer | repair | file |
|---|---|---|---|
| MX02 | `multisource.sum_incomplete`: the question "How much larger was ... total revenue ... than ..." contains the cue "total", read as a request for a sum across sources | bare "total/totals/overall/in all" no longer asks for a sum when the question compares (difference, "than", "how much more/less", change); explicit sum words (combined, together, in total, sum of ...) still do. Completeness also over-obliged the prose pointer "analysed by quarter in Table 1" (not a fact): pointers to a table/section with no figure are not owed | `multisource.py`, `completeness.py` |
| MX10 | completeness `unverified` for the xlsx (no obligation could be identified for a one-row sheet) made the whole answer partial | a document with no identified obligation is `complete` when the answer states a figure that only that document's cited passages print (not in the question, not a year). Otherwise it stays `unverified` | `completeness.py` |
| TV04 | (a) "31" in "1 April 2024 to 31 March 2025" flagged unsupported; (b) "(Mar)" flagged as an entity (month abbreviations were not recognised, only full names); (c) completeness owed a date sentence ("approved ... on 6 March 2024") and a reserves sentence whose only link to the question was the word "March" inside a date | (a) first/last day of a month that a cited passage names is a calendar fact (`_boundary_days`), any other day (15 March) and any question asking for a date get no exemption; (b) month abbreviations are month words; (c) calendar dates and fiscal-year labels are locators, not facts owed, and a month matched only inside a date is not a topical match; when the question asks for a date they are kept | `citation_audit.py`, `completeness.py` |
| TV09 | completeness owed "Total council" rows to a question about one line of the table | aggregate rows (Total/Subtotal/Overall) are not owed unless the question asks for a total. They still compete for question terms (so a weaker row does not inherit the term: this fixed a regression I introduced and caught in replay, MX03) | `completeness.py` |
| MP06 | "Pinewood Dental Group" (long form of the question's "Pinewood") not in the cited chunk | held when the exact long form is printed in a passage the model was shown AND its leading word is the question's own word. A look-alike company (Oakwood) or a form no passage prints is still rejected | `citation_audit.py` |
| MP10 | audit clean, derivation 67,446 / 612 = 110.21 verified, but `outcome.classify` capped every table `fallback` with a numeric contract at partial ("not a calculation") | the cap is lifted only when the audit recorded a verified derivation, `numeric_support` true and no violation | `outcome.py` (small edit outside my listed files; flagged for R1) |
| LD07 | hedged inference ("Based on this, it can be inferred ...") after a closing quote: the sentence-initial word "Based" counted as an unsupported entity | sentence start is recognised after a closing quote/bracket; connectives, hedges and function words (Based, According, Likely, However, Given ...) are never entity candidates, singly or as a leading word of a run ("Based Acme Corp" names Acme Corp). Hedge words on a verified fact never downgrade (no hedge-based rule exists; the only effect was the entity) | `citation_audit.py` |

Two verifier holes found by the mutation suite while doing this and fixed because they accepted invalid evidence, not as relaxations:
- the derivation verifier coincidentally "proved" a date's day number (`15` from `310 / 2024` as a percent): date day numerals are no longer derivation targets;
- "how much larger was the TOTAL revenue" let a sum pass the operation filter: when the question compares, "total" no longer allows a sum in `derivation.allowed_operations`.

### Replay (deterministic, no model; `round2/r3_replay.py`, `r3_replay_all.py`, results `r3_replay_all.json`)
Recorded candidate answers (run 20261223-201006) re-audited with the current code. Approximation: retrieved set = every chunk of each cited version; no table-engine record (so table-path answers are judged as prose); completeness over all chunks of the authorized documents.

| item | recorded | now |
|---|---|---|
| MX02 | partial, `sum_incomplete` | complete (no violation, completeness verified) |
| MX10 | partial, completeness unverified | complete (completeness verified) |
| TV04 | partial, `numeric_unsupported`+`citation_irrelevant` | complete |
| MP10 | partial (table fallback) | complete (verified ratio derivation) |
| LD07 | partial, `citation_irrelevant` | complete |
| MP06 (frozen run) | partial | complete |
| TV09 (frozen run) | partial | complete |

Denominators. Candidate run: 23 answered (non-abstained complete or partial) single-turn answers: 5 partial -> complete (the five items), 0 value-wrong answers newly accepted. Frozen run: 76 answered: partial -> complete 30 (25 before this change, +5: MP06, MX02, MX10, TV04, TV09), 0 value-wrong answers complete after the change. HEAD versus now differ only in those items plus PI02 (complete -> partial; that is R1's concurrent injection edit, not this work). The complete -> not-complete list (DX03, DX09, TV08, NC09, MX05, AM02 ...) is identical before and after my changes; DX03/DX09/TV08 appear only because replay has no table-engine record (the production table path supplies it) and were already present at HEAD.

### Negative mutation suite (new file, written without a safety denial): `services/document-worker/tests/unit/test_verification_mutations.py`
One synthetic family (Alpha Corp / Beta Corp). The valid answer is accepted by audit, multi-source check and completeness. Rejected or downgraded, each as its own test: wrong entity, wrong period (Q3 values for a Q4 question), wrong unit (GBP for USD), wrong operation (sum for a difference), wrong operand (80 for 90), wrong citation (figure cited to the other document), missing source evidence (figure in no passage), unsupported extra claim, unauthorized source (rejected, `unauthorized` true), missing source for a total (`sum_incomplete`). Plus a positive/negative pair for each false-negative repair above (Zephyr Holdings still caught after "Based"; 15 March still rejected; Oakwood still rejected; "Total" still owed when asked; a document the answer never used stays `unverified`).
Known gap pinned as a strict xfail: a scale word that contradicts the table caption (answer "USD millions", caption "USD thousands") is not detected. Not fixed (category 3 or later, not a false negative).
20 passed, 1 xfailed.

## 2. Follow-up carry-over (MT03, MT06): fixed for table-form answers
Cause confirmed from the stored thread: `thread.facts[].value` was `null` for every table-form turn ("Where Turbine is K-05: - Mar: 1,090 mwh ... Note: ... January to June 2025 ... Computed by Docket"), because `single_figure` found several figures in the prose.
- Worker: `status.resolved_value` reads the table engine's own record (one operand with no calculation, or one calculated result; complete, ungrouped, not abstained) and `ask_metadata` returns it as `resolved_value {number, unit}`. Nothing else is guessed.
- Proto: `AskResult.resolved_value: Option<ResolvedValue>` (omitted when absent).
- Kernel: `followup::resolved_figure` prefers the typed value, falls back to the single prose figure; used by `note_thread` and the scope-switch re-ask. Authorization isolation and the status <= outcome invariant are untouched (only the value of an answered, cited turn is recorded; versions still gate comparison).
- Tests (fixture worker has a `table_form` mode): `figures_from_table_form_answers_are_carried_as_typed_values_for_the_difference_and_a_pronoun_follow_up` (typed value 8000 in the stored thread; a pronoun turn "By how much did it change?" is also recorded with a value; "And April?" then "What is the difference?" gives `8000 - 6500 = 1500 INR` with 0 model calls); Python `test_the_engines_single_typed_figure_is_reported_and_nothing_else`; proto `resolved_value_passes_through_and_is_omitted_when_absent`.
- Residual: MT06 as graded asks for the change between the ORIGINAL and the REVISED version of one figure; a scope switch supersedes the original's fact, so "By how much did it change?" across versions is still not computed from the thread. The typed-value carry-over is what was missing for "difference" over two table-form turns; the cross-version change is a separate semantic (not done).

## 3. Subscript digits in the "Cited source:" line: ours, fixed
The raw worker answer already contained `h1₂₀₂₅` (not a client effect): `query/latex.normalize_latex` turned a bare `digit_digits` into subscripts for every answer line. The bare underscore form is now left alone when the token is a file name or identifier (another underscore, a file extension, or a 3+ letter run before the digit); the braced form `x_{12}` and `^` forms are unchanged. `test_source_check`'s pinned format needed no change. Test in the mutation file.

## 4. Kernel turn trace (MT10 NOTRACE): done
`Turn.diagnostic_trace` (optional, omitted when absent) carries the worker's opt-in trace unchanged for a kernel document turn (set where `AskResult` arrives; a scope-switch turn carries an array of its re-asks' traces). The opt-in is the existing one (`DOCKET_DIAG_TRACE=1` or the worker's `diagnostics` flag); the kernel adds no collection of its own, so retrieval/evidence for a kernel turn is observable only under that flag and bounded by the worker's cap. Test: `a_kernel_turn_carries_the_workers_opt_in_trace_only_when_the_worker_sent_one`.
Not done: the kernel does not itself pass `diagnostics: true` per request (AskRequest has no such field in this wire version); it relies on the worker environment flag.

## Tests run
- New: `tests/unit/test_verification_mutations.py` 20 passed + 1 xfail.
- Python unit suite: see final message (run once at the end).
- `cargo test --offline --locked -p docket-proto -p docketd`: proto 42 (was 40+1), lib 122, api 74, kernel 158 (was 156), all pass.

## Residuals
- A derived figure that coincides with a table cell is not recognised as derived (the derivation hook only runs on otherwise-unsupported figures), so the cell-binding check can flag it. Seen with a synthetic fixture only, not in recorded data.
- `outcome.py` edit is outside my listed paths; coordinate with R1.
- Entity expansion rule depends on the retrieved set being available (production passes it); with none, the long form is rejected as before.
- Wrong period on prose-only answers is caught only through the table-cell binding; there is no clause-level quarter check.
