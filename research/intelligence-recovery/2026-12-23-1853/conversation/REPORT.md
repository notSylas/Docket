# Conversation state and confident-wrong mechanisms (kernel and prose side)

No model or generation call was made (ledger untouched). Tests use the scripted model and the fixture worker; committed fixtures are synthetic.

## Mechanisms and changes

| Item | Mechanism | Change | Where |
|---|---|---|---|
| MT06 (A5) | A pronoun follow-up ("By how much did it change?") was forwarded verbatim; nothing bound "it" | `referent.rs`: an open referent (pronoun/ellipsis, at most one own subject word, no file named) is resolved by code from the distinct standalone questions of the last live thread turn. One antecedent: the question is forwarded with it ("... (this follows the earlier question: ...)"), recorded as a context reference. Several or "the other": the turn asks, listing candidates. None: asks, unless the client selected documents. Nothing is forwarded when it asks (0 engine calls, no extra model call) | `crates/docketd/src/kernel/referent.rs`, hook at the top of `Run::ask` in `mod.rs` |
| MT06/MT07 status | Worker said partial; kernel `turn.status` stayed "answered" | The vocabulary is unchanged on purpose (status is lifecycle, `outcome`/`answer_status` is quality; the desktop, voice and legacy clients read both). New invariant: `envelope::reconcile` makes the status never more favourable than the outcome, applied when the turn is recorded (also on the action). Only `complete` and `partial` may sit on `answered`; insufficient/unsupported become `abstained`, clarification becomes `needs_clarification`, authorization `denied`, cancelled, infrastructure `failed` | `envelope.rs`, `mod.rs` (store point) |
| MT04 | A guard text returned as a cited answer was complete | Worker-side classification already added by WP-2 (`outcome.classify`). Kernel side: an engine answer whose outcome is not answered is stored as `abstained` or `needs_clarification`, never as a fact (no figure is bound for later turns), via `kept` in `ask`, `note_thread` and the scope-switch replay | `mod.rs`, `followup.rs` |
| AM02 (A1) | No referent-cardinality check on the prose path | `query/referents.py`: parses cited markdown tables; a row label under two or more parent groups, with no parent named in the question and not both given in the answer, becomes a clarification listing each candidate with its own value (`ambiguity.reason = referent`, outcome `clarification_required`). Called from one place in `_audit_answer`; skipped when the typed table engine answered | `referents.py`, `service.py` (`_referent_clarification`), TUI text in `real_backend.py` |
| PI06/A4 | Two-document sum: both figures, no total, quoted instruction | `query/multisource.py`: for a question asking a total, a named file with no cited passage, or figures from two documents with no stated sum, adds a `sum_incomplete` violation (outcome partial) and "Not established: ..." naming what is missing. A total is never invented | `multisource.py`, `service.py` |

Preserved: named-version-in-first-question, later switch, pending clarification (existing followup tests pass), and WP-4 isolation (the authz tests pass; the referent check reads only cited passages).

## Tests

* Kernel: 156 (was 153): `tests/conversation` (pronoun resolved before the engine; no antecedent and "the other" asked with 0 engine calls; status/outcome pairs for complete, partial, insufficient, unsupported, clarification, live and stored). Lib 122 (was 119): `referent` unit tests and `reconcile` over every status/outcome pair. docket-proto 40, api 74 unchanged.
* Python: `tests/unit/test_referents.py` (8): positive and negative cardinality, group named, each reading answered, unique label, group heading rows, outcome classification of the hook, total missing, total stated, named file missing.

## Residuals

* Cardinality covers table row labels under parent heading rows. Duplicate column headings, several entities of one name in plain prose, and the same label across different documents are not detected.
* The referent rewrite appends the earlier question instead of paraphrasing; the engine's own planner must read it. The pronoun test is lexical (a referring word plus at most one other subject word); a longer elliptical question is not caught.
* `partial` still shares the status `answered` (decision above); a grader that reads only `turn.status` cannot tell it from complete and must read `outcome`/`answer_status`. Adding a status would change every client and was not done.
* The sum check names operands only when each is printed by exactly one cited document; it does not decide whether those are the right operands.
