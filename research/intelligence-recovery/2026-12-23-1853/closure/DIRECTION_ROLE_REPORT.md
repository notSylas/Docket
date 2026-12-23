# Direction and version-role verification (regression 3, TV04)

## Failure class
TV04 answered "reducing it from 310 (original) to 208 (revised), a decrease of 102" with the original figure attributed to the revised
document's chunk. Operands and magnitude were printed in cited chunks, so the figure audit passed; direction and version roles were never checked.

## Mechanism
New module `services/document-worker/src/docket/services/query/direction.py`, called from `citation_audit._audit` (new `version_roles` argument,
filled by `QueryService._audit_answer`). Contradictions become violations `direction_contradicted` / `version_role_mismatch`, which are members of
`enforcement.SUPPORT_CODES`; the figures of the offending sentence plus |A-B| are listed in `checked["direction_figures"]` and in
`unsupported_figures`, so the existing `enforcement.withhold` removes every claim carrying them (withdrawal when nothing material remains).

Checks (each flags only a positive contradiction):
1. `from A to B` + direction word (increase/rose/grew/higher ... decrease/fell/dropped/reduced/lower ...): word sign must equal sign(B-A); negation within three words flips the word; "no change" with A!=B is contradicted. "up to", "more than N", "at least" are not directions. Percent signs follow the same rule.
2. `A is [not] higher/lower/greater/smaller/more/less/above/below than B` and `A exceeds/surpasses B`: checked on the two figures (equal figures are neither higher nor lower).
3. Role claims: a figure labelled original/previous/prior/earlier/superseded/initial or revised/updated/amended/restated/latest/corrected (word before it, bracket after it, or "in the revised report") must not be printed only in cited passages of the opposite version role.
4. Chronology: in a version sentence, `from A to B` with A printed only in the new version and B only in the old is flagged; a direction word about a change between an old-only and a new-only figure must equal sign(new-old).
5. Labels inside the answer fix an orientation (old=a, new=b): direction words in sentences carrying |a-b| must match sign(b-a).

Version roles (`direction.version_roles`) come only from stored metadata: version status SUPERSEDED (old), the document layer's `supersedes_document_id` (superseding version new, target old), and role words in the stored file name/title; with two cited versions, one marked and the other unmarked, the other takes the opposite role. Equal roles or no marks give no roles, so role checks do not run (no guessing). The ingest records no old/new order for two files of one source, so the file-name word is the weakest link, used because it is what the metadata offers.

## Tests
`tests/unit/test_direction_roles.py`, 28 tests: regression-3-style wrong answer withheld and its correct twin untouched (audit level and through the real `QueryService.ask` with a scripted gateway and real FTS/LanceDB/resolver); flipped direction only; swapped roles only; both `from A to B` orders; comparatives with negation; percent sign; absent comparison words and unrelated uses untouched; unknown roles run no role check; figure printed in both versions not flagged; `version_roles` from file name, no-guess case, SUPERSEDED status. Mutation check: with `direction.check` stubbed to return nothing, 13 tests fail. Full `tests/unit`: 5946 passed, 4 skipped. No model generation (ledger unchanged, 597 lines).

## Residual gaps
- English only; no pronoun/anaphora resolution ("it rose" without both figures in the sentence is not checked); direction stated in one sentence and operands in another is checked only via check 5.
- Comparatives need both figures adjacent in the sentence; table-style comparatives and "by X more" magnitudes are not verified (magnitude stays with `derivation`).
- Roles: "old", "new", "current", "first" are deliberately not role words (too ambiguous); versions without a metadata or file-name mark and not paired by elimination get no role check. A file name saying "revised" is trusted.
- Chronology checks need a unique old-only and new-only figure; a figure printed in both versions is skipped.
- The Rust daemon's `envelope.rs::enforce` was not changed; it consumes the same record fields, but was not re-run here.
- Not validated against live model output (no generations allowed); the TV04 raw answer is reproduced with invented figures only.
