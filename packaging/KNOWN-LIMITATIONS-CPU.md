# Known limitations (Developer Preview 4, internal)

## Check answers against the source
- Answers can be wrong or incomplete even when they carry a citation that opens correctly. In testing on public contracts about 7 of 10 answers were correct, including some confidently wrong ones. Open the cited passage and read it.
- Clauses in long documents are sometimes not found, so Docket says it does not know.
- CSV files are indexed one cell at a time: questions that need two values from one row usually fail. Large CSV files are slow and memory-hungry (20,000 rows took about 14 minutes and 9 GB).
- PDF tables: headings are added to a continued table only when it starts the next page with matching columns and values. A different table with no headings that looks the same and starts a page right after another can receive the wrong headings. Added headings appear in the cited passage although they are printed on an earlier page. Text the parser puts in the wrong cell, or drops, is not repaired. Tables with only text columns may not get headings.
- PDFs imported with an earlier preview keep their earlier table reading.
- Comparison completeness is a lexical/numeric check with one repair attempt; it can miss meaning errors and can over- or under-flag.

## Managing documents
- Imported documents cannot be removed or revoked.
- Importing a revised file adds a second document named "name (2)"; both stay current.
- Documents imported with Preview 2.1 or earlier keep their old PDF page numbers. Re-importing an unchanged file does not read it again, and `--rechunk` does not select it. Use a new library folder to get corrected pages.
- Import copies files into Docket's folder; no per-document delete or retry buttons. Document selection is not saved across restarts; at most 50 documents per question; document list pages are 50.
- Evidence for answers older than the last 16 questions cannot be re-read; the saved excerpt is shown.

## Resources and formats
- Very large PDFs need several GB of memory. With little free memory PDFs are parsed one at a time, which is slower, and a PDF that crashes or hangs the parser can then stop the rest of that import.
- Large PDFs and scans are slow on CPU. .rtf and legacy Office files need LibreOffice.

## Platform
- Ollama and its two models are prerequisites and are not bundled.
- Ubuntu 24.04 x86_64 only; X11/Wayland desktop required. No installer UI, desktop menu entry, auto-update or code signing.
- Human keyboard-only and screen-reader validation has NOT been performed (automated checks only).
- The native file picker is an in-app browser; folders cannot be dropped.
- Not security-audited for untrusted multi-user machines: the local service listens only on a user-private Unix socket.
