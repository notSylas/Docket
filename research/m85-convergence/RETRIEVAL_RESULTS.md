# M8.5: retrieval and comparison

Verified by test with a scripted model (`tests/nexus`): a report follows a short name stated in a source, includes the file written under it, reports the budget difference, and leaves out a file that only shares a word. A check states which kinds of source held nothing.

In the frozen typed run (cases 12 and 28): fresh names, both budgets present, look-alike absent, incomplete coverage stated.

Arithmetic and comparison are deterministic code. Table fix: a date-parsing dependency had lowered decimal precision, refusing some large ratios.

Not measured: candidate recall or false-association rate over a larger corpus. Embedding and FTS5 candidate search were not added.

Observed defect, not fixed: a corrected draft preview added "the date in force in this thread is Tuesday 16 June" although the latest message moved it to 30 June (frozen typed case 24).
