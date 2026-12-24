# Technical debt

Recorded on 25 December 2026, when the native query path was integrated. Nothing here has been investigated further unless
said. Full regression, packaging and qualification wait for a release milestone.

## Not verified
- The full Python suite on the integrated code (a run was stopped before it finished).
- `tests/e2e/test_evidence_e2e.py` `test_11c` and `test_11d` time out on very large text; they also did on `99c7b45`.
- About 30 browser, nexus and mnemosyne tests in `agent/daemon/tests/kernel.rs` fail on the development machine, as before
  this work. A missing browser environment is the guess.
- GitHub CI, including the first build of the new search library there.
- Real-model answer quality: every end-to-end check uses a scripted stand-in.

## Native path gaps
- Python still does: import, document removal, the settings screen, and reads of a library with an old schema or a
  half-finished removal. A table whose passages were re-chunked goes to the worker for observation requests.
- No native calculation over Word or PDF tables, or over formatted spreadsheets.
- Publication: a claim in other words is published only for the rewrites listed in `publish/paraphrase.rs` (voice, "cost of",
  word order of one adjunct, unit and modal spellings, joined sentences). Synonyms, pronouns and two facts merged into a new
  sentence are still quoted. Real-model share of quoted answers is not measured.
- Stricter than Python: a figure restatement may not leave out any word of its source sentence, so "North was 1,100" from
  "North was 1,100 and South was 2,300" is quoted.
- Completeness is checked for prose answers only; computed table answers carry the change note but no completeness.
- No `openai_compatible` provider or HTTP proxy.
- "What is the total Daily Units in Harbor Menu Prices?" is refused ("one column at a time"); Python answers 157. The
  file name is probably read as a second column.
- Table citations print full chunk ids and omit Python's column-heading citation.

## Performance
- Several prose answers are slower than on the Python path. `publish/screen.rs` screens each passage twice, synchronously
  on an async thread (about 225 ms for twelve long passages), so cancel and deadline cannot interrupt it.
- The planner may retrieve twice for one question; stored table records are re-parsed on each lookup.
- Boot recovery, when it is needed, is still a Python process of about 800 MiB.
