# Kernel conversational follow-ups: MT03, MT06, MT10

No model generation was made (ledger still 491 lines). Tests use the scripted model and the scratch worker fixture with invented values. Line numbers refer to the parent commit of a6003cc unless marked "now".

## Causal chains

**MT03 (confident wrong, "What is the difference?" -> "1090 - 951 = 139").**
1. `followup.rs:99` `is_difference` routes the bare question to `difference_turn` (:335), which is deterministic (0 model calls).
2. `followup.rs:169` `difference()` orders the operands "larger - smaller" whatever the order of the turns, so the direction (April minus March = -139) is silently inverted and nothing says so.
3. `followup.rs:389` hands only that expression string to `Run::calculate` (`mod.rs:1516`), which re-traces the numbers against earlier actions, keeps only the unit when it is a currency (`mwh` is dropped, `a.values` unit null), and never copies evidence or citations (`turn.citations` empty, `action.evidence` empty).
4. `Fact` (store.rs) held only question, value and versions, so the operands' citations were not available even in principle. The answer text is the bare expression, status `answered`.
Root cause: an unlabelled number with no direction, unit or provenance was a valid answer shape for the follow-up path.

**MT06 ("By how much did it change?" -> "not an arithmetic expression").**
1. `classify` (:79) returns `None` for a question starting with "how"/"by how much" (the leading-word guard), so there is no deterministic change move at all.
2. The pronoun reaches the planner (1 generation), which proposes a `calculator` call whose "expression" is prose (`mod.rs:1521` rejects it).
3. Even for a deterministic path the facts were unreachable: the original-version turn had been replaced by the switch ("Use the revised report instead") and `Context` (`mod.rs:~875`) drops every turn whose thread is `superseded_by`, so the pair (original, revised) of one measure never exists in `context.turns`; and `difference_turn` refused any two figures on different versions.

**MT10 ("... in that quarter ...").**
1. Nothing read deictic period words. The planner kept "that quarter" in the question (`documents.ask`, `origin: model_proposed`) and the engine computed for every quarter. `referent.rs` only handles open referents with at most one own subject word; this question names its own subject, so `open_referent` is `None`.

## Design decisions

* One pure module, `kernel/compare.rs` (new), no model, no clock. `followup.rs::compare_turn` replaces `difference_turn`'s arithmetic.
* **Operands** are `Fact`s now carrying the answer's `cites` (store.rs; `serde(default)`, so old stores load; a fact without cites is "no source" and is never an operand; `store::erase` clears them on source removal, which a removal test caught). A fact must pass `followup::usable` (P0-A: complete, answered, not revoked/unpublished) and have a value and citations.
* **Comparability** (`compare::comparable`): same unit (including scale words kept in the unit string, and "no unit" vs a unit), same measure/entity key (question words minus period, version, file-name and filler words; a pronoun follow-up's stored question is read as its antecedent), differing in exactly one respect: the period, or (change only) the document version. Different unit, entity/measure, both version and period, identical figures, a missing source: a clarification that names the reason; no calculator action, no figure.
* **Direction convention.** Operands are ordered by when they were resolved. "Change" is counted second minus first ("from A to B"), signed, with increase/decrease/no change, and "Direction: B minus A" is printed. "Difference" has no stated direction, so it answers with the size of the gap, names the higher operand, and also prints the signed second-minus-first value so no reader has to guess. Percentage change (only when asked: "percent"/"percentage"/%) is relative to the first operand; zero base says it is undefined.
* **Provenance.** Operands are labelled by their period (or by their document when versions differ), carry the unit, the answer lists the sources, `turn.citations` is the union of the operands' citations, `action.evidence`/`derived_from`/`refers_to` point at the operands. Status stays `answered`/`complete` only for such a labelled, cited answer.
* **Change across versions** reads the turns a scope switch replaced (`Context.replaced`, partitioned from `turns` after all authorization filters, so out-of-scope or barred evidence is excluded exactly as before). They are read only by a change of one measure and one period; they are never question context. A plain "difference" across versions still asks which version (unchanged contract).
* **Change detection** (`compare::is_change`): a change word and nothing else of its own (no anchor, no subject word). "How much did revenue change?" and "What changed in the contract?" are not follow-ups. With fewer than two facts the move falls through to the existing referent path.
* **Deictic period** (`Run::ask`, before the planner's question is traced): "that/this/same + quarter/month/year/half" is resolved from the usable facts' questions of the live thread. One distinct period (same quarter written twice is one) is substituted ("Q3 2024"), or appended when the planner dropped the phrase, and recorded as a context reference. Several periods, or none, ask which and forward nothing to the engine.

## Tests (no generations)

* Lib 129 (was 124): `compare::tests` x5 (change vs own-subject questions; comparable positive plus mutations unit, entity, missing citation, missing value, identical; versions allowed only for a change and not with a period change; direction, sign reversal, zero base, no difference; deictic one/several/none).
* Kernel integration 173 (was 166): new `tests/comparison` x6 (difference labelled with operands/unit/direction/sources/citations; change and percentage; change across original and revised versions, plain difference still asks; unit mismatch and entity mismatch refused with a same-entity positive twin; withdrawn/qualified turn never an operand; that-quarter one/dropped phrase/two/none/month). `tests/followup` expectations changed on purpose: the old bare "8000 - 6500 = 1500 INR" answers are now labelled, and the difference's dropped reason is `superseded_by_new_version` because it now carries its operands' evidence.
* Mutation checks run: no measure check -> 1 lib + 1 integration fail; no citation requirement -> 1 lib fails.
* docket-proto 44, api 74, computer 7, pageread 4, all pass.

## Gaps (honest)

* Measure/entity equality is lexical over the standalone question (five-character stems). Paraphrased questions about the same measure would be refused (safe), and two questions whose differing word is a stop/filler word would be treated as the same measure (unsafe direction, not observed).
* The period reader knows months, years, Q1-4, FY, ordinals plus quarter/half/month/year/period; not week numbers, "H1 FY24" forms beyond h1/h2 tokens, or non-English months.
* "That quarter" is read from facts' question text, not from the engine's resolved column or period (the worker does not return a typed period). The substituted period is not verified against the cited table.
* The change move needs two distinct facts. A change request over three or more figures takes the two newest; there is no "which two" selection beyond clarifying when they are incomparable.
* Percentage change is rounded to two places for reading via the existing `percent` helper; the recorded value is exact.
* MT10's share computation itself ("beverages / group") is still the worker's text-path job: this change only guarantees the period reaches it as one period and that the question is never forwarded with "that quarter". Whether the engine then computes the share correctly was not measured (no generations).
* No effect on the real corpus was measured; the three exposed cases were reproduced structurally with invented values.
* The deictic hook sits in `Run::ask`, so a planner that routes "that quarter" elsewhere than `documents.ask` is not covered. The old stores' facts have no `cites`: a follow-up arithmetic over a conversation recorded before this change asks instead of answering.
* Worker files were not touched.
