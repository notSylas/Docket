# Cross-capability results

## Screen and file
The portal project on screen is compared with workspace files that name the same project. Real Qwen4
(`check-compare.json.out`, development): differences in budget and sign-off each with quotation and source, "only the screen
states: Deadline", nothing written, task completed. Deterministic test: another project's file is not used. A report file is
written only if asked, after approval (existing M8 step; not re-exercised from a screen comparison in M9.1).
In the frozen clinic run this was **not exercised** (allowance used up).

## Background work
Deterministic test with a 5 s model delay: while the comparison runs, an unrelated question and "what tasks are running?"
are answered, a second task is cancelled, and the first still completes.

## Recorded audio (`audio.json`, synthetic speech, no microphone or speaker)
7 of 10. Speech was recognised in all ten. "explain the display", "what changed?" and "open the Cobalt project" were **not
exercised**: the development allowance ran out. "compare" then compared the form page that was on screen and the task could
not finish; "cancel the comparison" found it already finished.

## Project navigation
Portal projects open by name in both layouts (studio table, clinic cards: existing kernel tests). M9.1 adds: a page linked
from the first page opens directly instead of the model exploring. No new layout was written for M9.1.
