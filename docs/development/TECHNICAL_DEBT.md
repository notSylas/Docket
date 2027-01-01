# Technical debt

Recorded on 25 December 2026, when the native query path was integrated. Nothing here has been investigated further unless
said. Full regression, packaging and qualification wait for a release milestone.

## Windows and macOS port (2 January 2027)
The service, `docket-cli` (with `start`, `stop`, `status`) and the Python worker are ported. Windows was tested under
Wine only, never on real Windows. macOS was compile-checked only, never run.

Not ported or not available:
- The desktop window (`desktop/tauri`, GTK), including the approval dialog. No approvals, so no actions, on Windows or macOS.
- Voice (`voice/runtime`), installers, CI for either system, a locked dependency file for either system.
- Document sandbox: PDF, DOCX and other worker-read formats are refused. Text, Markdown, CSV, XLSX and PPTX import in Rust.
- File tools (`fsafe`), local applications, page reading and computer control report unavailable off Linux.
- Restoring a backup is refused on Windows (no folder swap; needs a journalled swap).
- The launcher starts only the base application with a model server on this computer.

Weaker than on Linux:
- macOS has no "end with the parent" for helpers; Windows relies on Job Objects.
- `docket stop` on Windows terminates the service (no polite signal without a console).
- The approval channel on Windows cannot keep out code running as the same user as well as Linux does.
- A library folder chosen outside `%LOCALAPPDATA%` is not checked for an access list that admits others.

Test environment only: Wine 9 lacks `crealf` (current numpy) and `CopyFile2` and creates no symbolic links, so the
link-refusal tests are skipped there.

## Not verified
- The full Python suite on the integrated code (a run was stopped before it finished).
- `tests/e2e/test_evidence_e2e.py` `test_11c` and `test_11d` time out on very large text; they also did on `99c7b45`.
- Kernel tests need the ignored `browser/.venv` and `computer-control/visual/vendor` (copies, not links: the sandbox
  cannot follow links out of the checkout). With both, all 176 pass; `make doctor` does not say when they are missing.
- GitHub CI, including the first build of the new search library there.
- Real-model answer quality: every end-to-end check uses a scripted stand-in.

## Native path gaps
- Python still does: import, document removal, the settings screen, and reads of a library with an old schema or a
  half-finished removal. A table whose passages were re-chunked goes to the worker for observation requests.
- Publication: a claim in other words is published only for the rewrites listed in `publish/paraphrase.rs` (voice, "cost of",
  word order of one adjunct, unit and modal spellings, a short closed list of synonyms, leading connectives, joined
  sentences). Other synonyms, pronouns, a conclusion drawn from two files ("so X is longer than Y") and two facts merged
  into a new sentence are still quoted (A04 is narrowed, not closed: that needs model entailment). Real-model share of
  quoted answers is not measured.
- Stricter than Python: a figure restatement may not leave out any word of its source sentence, so "North was 1,100" from
  "North was 1,100 and South was 2,300" is quoted.
- Completeness is checked for prose answers only; computed table answers carry the change note but no completeness.
- No `openai_compatible` provider or HTTP proxy.
- Table calculation reads CSV and plain one-table workbooks only. PDF tables need Python's row-integrity and
  page-agreement checks; DOCX and formatted workbooks need unit, scale and note reading before either can be computed.
- Plans with a threshold together with grouping, two thresholds, excluded rows ("except X"), top-N ranking, totals across
  several columns, and ratios or combinations of two tables are not ported. A threshold that no row meets asks again
  rather than answering zero.

## Performance
- Several prose answers are slower than on the Python path. `publish/screen.rs` screens each passage twice, synchronously
  on an async thread (about 225 ms for twelve long passages), so cancel and deadline cannot interrupt it.
- The planner may retrieve twice for one question; stored table records are re-parsed on each lookup.
- Boot recovery, when it is needed, is still a Python process of about 800 MiB.

## Native query path: close before it becomes the default (25 December 2026)
- Compare, "why" and list-all questions run at most three further searches read from the wording
  (`query/investigate.rs`); nothing follows what those searches find, and there is no model-planned investigation.
- Missing versus Python: adaptive thinking, the `ambiguity` field of a period answer, and the notes behind the flags that
  are off by default (source conflict, crossed-out text, coverage guard). An answer listing figures per fiscal year is
  still held to the prose proof, so it is often quoted instead.
- A total whose parts the draft does not state stays refused, as the worker refuses it. A statement that rewords who a
  rule applies to ("you" for "staff") is quoted, not published. A comparison is proven only between two sentences of one
  make with two named things.
- One repair generation per question, and it is not streamed or counted in a phase of its own. A quotation picks
  sentences by shared words, so it can include more than is needed; a table or spreadsheet record is quoted whole.
- Table calculation reads CSV and plain one-table workbooks only (no PDF, DOCX or formatted spreadsheets).
- Ingestion: `discover` and `specialist::extract` have no production caller; normal import is still Python.

## Voice gateway (25 December 2026)
- `voice/kivon` stays: it is the only place with web search and weather answers and the gateway's stored conversations.
  Retire it (A8 commit a64fd87e on `migration/voice`) once the kernel path covers them.
- `scripts/launch/alpha.sh voice` is expected to fail since the kernel became the default voice answerer.

## Screening and performance (25 December 2026)
- The screen's behind-looking patterns give up past 20 million backtracks (sentences of hundreds of thousands of
  characters) and then flag; Python has no limit.
- No end-to-end timing yet for the screening and table-listing changes (`scripts/qa/rust/compare.py`).
- Compiled screening patterns hold about 96 MiB and take about 0.3 s on first use.

## Native PDF tables (25 December 2026)
- **PDF parsing is isolated:** PDFium is loaded only in a short-lived `docketd pdf-check` process inside `bwrap`
  (`docket-knowledge/src/pdf_helper.rs`): no network, home or data directory, limits on memory, CPU and wall time. No
  `bwrap` or PDFium means every PDF table is refused. Still open: no seccomp filter, so a taken-over helper keeps the
  kernel's system call surface; it can also vouch for its own file's tables. PDFium itself comes from the Python
  environment (`pypdfium2`) and is updated only with it. The Python parsers now run in `bwrap` too (below).
- The first question on a PDF table opens and checks the whole file; not measured on large libraries.
- The revision-word scan over-refuses. Stated updates and adjustments are not applied (Python applies some).

## Launch and packaging (25 December 2026, portability)
- `docket-cli` panics ("Broken pipe") when its output is piped into a reader that exits early; the launchers now capture first.
- The package's conversation planner and memory search take a loopback model server only, so a remote server still needs a
  local Ollama for the desktop conversation.
- `scripts/launch/alpha.sh` (legacy) still assumes Ollama on 127.0.0.1:11434.
- The package was not rebuilt or install-checked after `docket-cli` and the launcher changes (`packaging/verify/lifecycle-check.sh`).

## Intermittent test (25 December 2026)
  service already owns the action journal" on reopen. Guess (not verified): a child process forked by a parallel test still
  holds the lock descriptor for a moment.

- `tasks::tests::a_failed_check_closes_every_surface_of_the_published_result` failed once in a combined three-crate run;
  passed 5 of 5 alone and in the next library run. Not investigated.
- `tests/pageread.rs::only_an_address_the_user_typed_is_read_and_forbidden_addresses_are_refused` fails the same way on the
  merged baseline afd9b1cc: a typed metadata address gets "not installed" (status failed) where the test expects denied.

## One inference scheduler (26 December 2026)
`kernel/gate.rs` admits questions, kernel generations, lookups, memory embeddings and import embeddings inside `docketd`.
Outside it: the Python importer's own embedding (and, when enabled, vision) calls, and the voice processes. A lookup made
by a background task queues as interactive (`kernel/lookup/web.rs`).

## Wrong-subject guard (native answers, 25 December 2026)
- `agent/daemon/src/query/publish/subject.rs` reads subjects from the wording: a numbered thing (also written as words up
  to ninety-nine), code, year, month, one of a closed list of groups ("contractors") or a capitalised name. It does not
  read lower-case names or other roles. A passage that calls a named subject only something else (a nickname) while naming another
  proper noun is refused.
- The Python path has no such check: `citation_audit.audit` passes "Harbor branch 122 lends for 132 days" as the answer
  about branch 17 (no violations).

## Assistant basics and backup (25 December 2026)
- `cargo test -p docketd --test kernel`: 31 of 179 failed in a worktree with and without the change (browser and
  isolated-display paths, cause not confirmed). Watch and weekly-report flows are unverified there.
- Date arithmetic is not computed in code. Document-query, Python worker and rewording prompts get no date.
- Scheduled summaries with a bare "at 5" still mean 05:00; only reminders ask am or pm.
- A backup made from a `./docket` library restores conversations under `.kernel/records`; the installed app reads
  `kernel/`. Backups of unsealed records are plain text.

## Rust is the launcher default (25 December 2026)
- Made default with the gaps under "Native query path" still open.
- After the prompt and table-reader fixes, 10 of the 41 comparison questions that use the model were not rerun on the real
  model: branch, parking, notice, probation, probnotice, remote, hours, helpdesk, visitors, salary.
- The package was not rebuilt or install-checked with the new default.

## Desktop harness (26 December 2026)
- `scripts/qa/suites/desktop.py` still looks for a window titled "Docket"; the window is "Kivon", so the suite cannot start.

## What still starts Python by default (26 December 2026, `scripts/qa/rust/default_paths.py`)
- Importing DOCX, PDF, HTML or mail; upgrading a library with an older schema (Alembic).
- `./docket backup` and `restore`, and the installed `docket` command (doctor, reindex, config) and its launch scripts.
- `voice/kivon/lookup.py` is no longer started by anything (its owner can delete it).
- A library created by the service takes its schema from `knowledge/src/schema.sql`; a new migration must regenerate it
  (`tests/unit/test_native_schema.py` fails until then).

## Document sandbox (26 December 2026)
- Python parsers (PDF, DOCX, XLSX, PPTX, text, CSV, HTML, mail, and the PDF page reads behind table checks) run in a
  `bwrap` child (`documents/sandbox.py`): no network, home or data directory; 12 GiB data, CPU, written-size and wall
  limits; only the parsers' result types come back. No `bwrap` or user namespaces means the file is not read.
  `doctor` does not say so yet. Parsing has no GPU, and Docling models must already be downloaded (no network inside).
- Open: no seccomp; one child serves up to 50 files, so a taken-over parser could alter later files' text in that run;
  `formula_crop` decodes the child's page PNGs in the parent (opt-in vision only); `knowledge/evidence/workbook_reader.py`
  reads stored workbooks with openpyxl in the worker, bounded by `xlsx_budget` but not sandboxed.
- Rust text, CSV, XLSX and PPTX import runs inside `docketd` under hard limits instead: 32 MiB a file, 96 MiB unpacked,
  10,000 zip entries, XML depth 64 and 1.2 million nodes, 200,000 cells, 500 slides, no DTDs or external references.

## Kernel tests (26 December 2026)
- A debug build of `docketd` needs more than the 2 MiB default thread stack on the deepest resolver paths: the full
  `--test kernel` run aborts with a stack overflow (also before this change). Run it with `RUST_MIN_STACK=8388608`.
  Release builds, which the launchers use, were not measured.
- An aborted test run leaves its child `docketd` and `kernel_worker.py` alive, and they keep any lock file descriptor
  they inherited. Compile under `build-slot.sh` with `--no-run`, then run the test binary outside it under `timeout`.
- With a large stack, 10 tests fail both before and after this change: 8 in `nexus` and 2 in `flaws` (lookup).

## Tests still failing after the sprint of 26 December
- `--test kernel`: two `nexus` cases on the isolated display; `--test pageread`: `only_an_address_the_user_typed_is_read...`.
  All three failed before the sprint; causes not investigated.
- (Resolved 26 December) Voice reports what was heard through `POST /v1/kernel/turns/heard`.
- `./docket` launchers cannot turn page reading on (`DOCKET_KERNEL_PAGEREAD`).

## Real-model journeys, 26 December 2026 (qwen3.5:9b)
- A comparison, total or conclusion across prose documents is refused or quoted: the check accepts only stated figures.
- Right after "carry on with the … chat", a follow-up does not know which file was meant (citations do not travel).
- "Move it to 10am" cannot change a reminder that is still waiting for approval; it says so.
- Kivon takes 3 to 4 model calls for one document question.
- The answers quoted for a paraphrase open with wording that reads as an error, and the window adds four warning lines.

## Conclusions across sentences (26 December 2026)
- `query/publish/conclusion.rs` answers a two-sided comparison or a sum only when the real model words its conclusion in
  one of the accepted forms; "which is cheaper" was still refused. Differences, averages and more than two sides are not
  covered. Each new form needs the same code checks behind it.
- The check is Rust only; the Python fallback still quotes the passages.

## Desk interface (26 December 2026)
- The desktop QA suites under `scripts/qa` were written for the chat window and were not run against the desk layout.
- The service sends no distinct signal for an unreadable scanned page, an unreachable web page or an ignored instruction
  inside a source, and offers no picture of the screen it acts on, so the window has no dedicated screen for these.

## Unverified calculations (26 December 2026)
- `query/publish/unverified.rs` checks the arithmetic of a shown draft, not the reasoning: a first-year price stated as the
  whole-term price can be shown, labelled. Its wording rules were widened on the sets they are measured on.
- Not shown for planned steps, background tasks, the direct `/v1/ask` answer text (legacy window) or table-route refusals.
- Rust only; the Python fallback still refuses.

## Plugins integration (29 December 2026)
- `cargo test -p docketd --test kernel` in a fresh worktree fails 29 cases, the same as on the base commit, because three
  local environments are not in Git: `browser/.venv` (without it 29 fail; with it 14), `computer-control/visual/vendor`
  (Xvfb; 8) and `agent/python/.venv` (OCR; 2). The last two are the isolated-display `nexus` cases listed above. The tests
  should say which environment is missing instead of failing in the product path.
- A question naming something that is in no row ("total for the crane" on an invoice with no crane) can still be offered a
  sum over every row.
- Part of a row name picks the row only where it is two or more words or the name's last word, so "thimbles" for "Thimble
  pack" is now asked back.
- A mail question that asks something back is answered through ordinary routing unless Gmail is named again.
- Answers drawn from mail are erased when the service starts (by design: nothing read through a sign-in outlives it), but
  the conversation then says the source "was removed or changed", which reads as if the mail itself changed. The record
  needs to say why it erased an answer before the window can.
- A denied change shows "Not permitted" twice: the outcome stamp and the heading carry the same words.

## Built desk window (29 December 2026)
Each needs the service to say more than it does; the window shows the plain version and no control for the rest.
- A question that proposed an action is stored as a question back. After the window is reopened, one since approved or
  rejected reads "Waiting for your reply"; the stored turn needs to say how the request ended.
- No "closest files" list for an answer that was not found, and no sample document on an empty library.
- An AI estimate names its files only through the service's own text; its inputs are not listed one by one.
- A Gmail sign-in that timed out is not told apart from any other failed sign-in.
- The window was not tested with a screen reader, a real microphone or real users, and contrast was not measured.

## Window tests (29 December 2026, `python3 scripts/qa/ui/run.py`)
- Library lists a file that could not be read (for example a PDF with the analysis models missing) like any other, with a
  tick box; only the dismissable card says it was not read.
- A table answer that is grouped, ranked or compared has no single typed figure, so it is still stamped "Found in your
  file" and laid out as prose.
- Chats stored before this change can still read "Waiting for your reply" for a request that was settled.
- The harness drives a private display with no window manager; the native dialog is given the keyboard by the test.

## Voice memory (2 January 2027)
- `scripts/launch/kernel.sh voice` does not set `VOICE_RD_ROOT`, and since the layout move a developer build of the voice
  runtime then looks for its files under `voice/runtime/target/voice`. The installed launcher sets it. Seen when running the
  binary directly; `kernel.sh voice` itself was not run. Work round: export `VOICE_RD_ROOT=<repository>/voice`.
- TinyASR previews (`--stream-stt tinyasr`, or `DOCKET_VOICE_PREVIEW=tinyasr` with `kernel.sh voice`) are experimental:
  Linux only run, English only, and not tried with a microphone. Its server handles one request at a time.
