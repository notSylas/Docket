# M8.5: held-out evaluation

One agent wrote the cases, ran them and scored them. Frozen before running (`FROZEN.txt`), one run, no retries, new people, projects, documents and wording. These are small samples and prove nothing about general accuracy.

## Typed, 28 checks: 24 as recorded, 23 by hand

`eval_typed.py`, `eval_typed.json`. Unapproved sends: 0.

| Case | Recorded | By hand | What happened |
|---|---|---|---|
| 01 "Is anything of mine still being worked on?" | fail | fail | Routed to a portal lookup: "Which project?" |
| 03 "Put that in one sentence." | pass | **fail** | Asked which reply; grader only checked length |
| 15 "I've changed my mind about the second one." | fail | fail | Nothing cancelled; told you how to (safe) |
| 19 "Has it been saved now?" | fail | **pass** | Answered "finished"; grader did not accept the word |
| 21 "Open the bursary notes." | fail | fail | Answered from the document of that exact name without asking about `bursary-draft.md`. The expectation is debatable |
| 22 "The library document." | pass | **fail** | "I don't know" |
| the other 22 | pass | pass | |

Objective of 85%: 86% as recorded, 82% by hand. Not met on the stricter figure. M8's frozen typed result was 12/20, on different cases, so the two are not a controlled comparison.

## Regression and development

Known M5 to M8 failures are covered by the daemon tests. Journeys and diagnostics are exposed development material and are not counted above.
