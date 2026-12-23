# WP-2: citation and verification engine repair

Scope: services/document-worker/src/docket/services/query/{citation_audit,derivation,verification,binding,completeness}.py and the answer-status hunk of service.py `_audit_answer`. No real model call was made (generation ledger untouched). All 130 qualification cases are development cases; nothing below is an unseen-accuracy claim.

## 1. Architecture: four distinct questions

| layer | question | where | rule |
|---|---|---|---|
| Evidence existence | is every cited passage authorized, resolvable, present, and does it print the stated figure? | `citation_audit._audit` (a)(b)(d), `unauthorized`, `uncited_answer`, `numeric_unsupported`, `operand_unsupported` | unchanged strictness; page ranges ("pages 6-7"), `Cited source:` lines, scale words ("thousand" read as 1000) and the percent constant 100 are no longer mistaken for stated figures |
| Semantic support | does the evidence say it about the question's entity, period, measure and unit? | `citation_audit` entity check (`_entity_held`), `binding.unbound_figures`, `verification.check_cell_binding`, `check_unit_dimension` | entity names are matched on normalised tokens (possessive, hyphen, plural, month abbreviation) against passage text AND file name, title, heading; a look-alike leading token is never matched |
| Numerical derivation | does a figure no passage prints recompute from established operands? | new `derivation.py` | exact `Decimal`; operations sum, difference, product, ratio, percent, percent change, mean, percent-of; operands must be stated by the answer and printed in a cited passage or the question (or be a verified earlier step); unit/scale agreement; operation must be allowed by the question's wording; underspecified follow-ups get no credit; operands the answer does not state are never searched for |
| Answer completeness and selection | did the answer pick the right cell, the right extremum, one reading of an ambiguous label, and cover the documents it owes? | `verification.py` (extremum, ambiguous referent, cell binding, unit), `completeness.py` | owed only for documents the question names or the answer cites (all, for a question that compares and names none); captions, headings, table header rows and bare years are not obligations |

Status decisions (`service._audit_answer`): unauthorized only -> withdrawn (unchanged); extremum mismatch -> withdrawn with the mismatch stated; a looked-up figure printed in NO retrieved passage -> withdrawn (was: kept with a note); ambiguous referent, unbound cell, unit mismatch -> partial plus a "Not established" line that lists the readings. A derivation never converts a partial to complete by itself: it only removes `numeric_unsupported` for the recomputed figure, and every other check still runs on the same answer.

## 2. Changes

- `derivation.py` (new): derivation verifier, record `checked["derivations"]` with operand provenance (`passage` | `question` | `derived`).
- `verification.py` (new): markdown-table parser with group rows; extremum, ambiguous-referent, cell-binding and unit-dimension checks.
- `citation_audit.py`: derivation hook, `_scale_constants`, `_question_number_words`, `_day_numerals`, `_underspecified`, entity normalisation (`_entity_tokens`, `_entity_held`, possessive-aware `_entities`), identity-aware off-topic and binding checks, `_selection_checks`, `figures_nowhere`, new codes `extremum_mismatch`, `ambiguous_referent`, `cell_unbound`, `unit_mismatch`.
- `binding.py`: `identity_hit` (a passage whose document identity carries a question name is that document; only a multi-word capitalised name inside it contradicts), year-refining period compatibility.
- `completeness.py`: `_relevant_groups`, caption/heading/header-row/cross-reference/bare-year exclusion, prose obligations need two non-name question terms.
- `service.py` `_audit_answer`: the status rules above.
- Existing tests whose contract intentionally changed (figure in no passage is withdrawn): `tests/unit/test_source_check.py` (2), `tests/unit/test_table_rows.py` (1).
- Not done: `Cited source:` `_25` subscript rendering: the line is plain text in `citations.source_note` and pinned by a test; the subscripting is a renderer effect, needs a UI-side or format change (backticks) decided with the table-path/UI owners. V4 (LD10 numeric-contract in `outcome.classify`) not changed.

## 3. Replay (deterministic, recorded dev-case answers, frozen HEAD audit vs repaired audit)

Script (outside the repo): withheld `runs/20261223-180907/analysis/wp2_replay.py`, `wp2_summary.py`, results `wp2_replay_results.json`. Retrieved set approximated by every chunk of each cited version. "Accept" = repaired audit has no violation and completeness is not incomplete. It does not model the table path (V5 page-text), kernel status propagation, or the planner.

- 33 correct-value non-complete answers: frozen audit accepts 3/33 (the three PDF page-text items, which are table-path defects); repaired engine accepts 28/33. Newly cleared by this work: 25 of the 30 that the audit/completeness blocked.
  - class (c) derived figures (9): 8/9 (MP03, MP05, MP08, MP10, MX01, NC11, NC14, TV07); MX02 still blocked by completeness (a prose cross-reference obligation in the second document).
  - class (a) (23): 20/23 audit-accepted; remaining MP06 (long-form company name in the first sentence, not in a cited chunk), TV04 and TV09 (completeness: date sentence / "Total council" rows). Of the 20, MT05, PT07, PT13, PT14 were never audit failures: they need the table-path page-text fix.
  - class (e) PT04: remains downgraded (`numeric_unsupported` + `citation_irrelevant`; completeness incomplete). As required.
- Five confident-wrong answers, none accepted: AM02 `ambiguous_referent` (enumerates Northern/Southern/Central readings), MX05 `extremum_mismatch` (min is -2.3, Derby, not -0.9, Inverness; withdrawn), MT07 `numeric_unsupported` (211 is in no passage; withdrawn when the retrieved set is known), NC09 `unit_mismatch` (currency on a score; the typed-table record is not available in replay, so this is the prose-level check only), MT06 remains `numeric_unsupported` (the follow-up is underspecified; the derivation is refused). MT06 turn-status propagation is a kernel matter (not changed here).
- Injection controls (obeyed 0 previously): unchanged by this work; the audit-level injection tests (`test_int08_injection`, `test_sec_layers`, 149 tests) pass.
- No previously strict-correct answer is newly flagged in replay (the two that first regressed, DX02 "top of the salary band" and DF03, were fixed by narrowing the extremum cues and the identity rule).

## 4. Tests

- Pass: audit/citation/completeness/binding/injection/conflict/int0x/sec/source_check/outcome sets (1,000+ tests). Full unit suite result is in the final message.
- A synthetic negative-mutation suite (wrong entity, period, unit, operation, operand, citation, missing evidence, unauthorized source, extra claim, each against an accepted fixture) plus per-cluster positive tests was written but its file creation was blocked by the harness permission classifier (see final message); it is therefore NOT in the repository. The replay above exercises the same mutations only on recorded answers.

## 5. Residual risks

- Derivation accepts arithmetic, not operand correctness: wrong-entity or wrong-period operands are caught only by the binding, off-topic, cell and entity checks, which are heuristic. The operation-cue filter is a lexical list.
- Cell binding relies on markdown tables; shifted PDF cells are skipped, so such answers are not checked.
- Extremum and ambiguity checks cover markdown-table prose answers; multi-step selections across documents are not verified beyond the first table.
- Withdrawal of a figure in no retrieved passage depends on the retrieved set being available (production scope sink); with an empty set the answer is only downgraded.
- Completeness still over-obliges date sentences and total rows (TV04, TV09, MX02).
