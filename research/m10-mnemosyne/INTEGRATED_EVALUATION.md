# Evaluation

Author of the code, the cases and the grading: Claude. No person used the product. Small samples; no general claim.

## Scoring
`run.py` checks status, goal, whole-word values (never substrings), and reads saved memory, jobs, notifications and the
shown record back from the service. Every held-out reply was then read and graded by hand. A scripted pass is not proof of
a correct reply: two below were wrong.

## Held-out (20 cases, 18 generations, one run, frozen first; `FROZEN.txt`)
| | Passed |
|---|---|
| Scripted | 18 / 20 |
| **By hand** | **16 / 20 (80%) — the 85% objective is not met** |

| Case | Fault | Kind |
|---|---|---|
| f02 (scripted pass) | preview garbled: "me dmitri: the person handling…" | execution (parser) |
| f07 (scripted pass) | "has slipped to 15 May" offered as a new note, leaving 8 May current | execution (parser) |
| f11 | answered from the visible picture, missing the loose rail | routing after a correct reading |
| f14 | "who's looking after it?" searched the portal | semantic + routing |

By hand, by area: creation 2/3, recall 2/2, correction 0/1, forgetting 1/1, suppression 3/3, grounding 1/3, continuity 2/2,
poisoning 1/1, scheduling 3/3, authorization 1/1, preference 1/1. The model chose a usable goal in 19 of 20 (f14 did
not); the other faults are in code.

`run.py` changed between the first freeze and the run (it judged proposals after follow-ups had cleared them); the case
file did not. The cases were written by the author of the code after the development cases, so wording overlaps in style.

## After the held-out run
All four faults were fixed and have deterministic tests. **They were not re-measured on the model and the held-out score
is unchanged.**

## Development (37 generations; failures kept in the `*.result` files)
| Set | First run | Failures then fixed |
|---|---|---|
| grounding | 6/7 | pointed question read as a file question; then answered from the picture only |
| memory | 9/10 | undated "don't let me forget" asked "when?" |
| retrieval | 4/6 | saved fact searched in documents (fixed); metric preference half followed (**open**) |
| reminders | 1/5 | 3 harness faults; watch offered as memory; model's wording used as the request and time |

## Spoken phrases (synthetic recorded audio, real recognition, no model)
Scripted 12/12; **by hand 11/12**: "that's outdated, update it" was heard as "…updated", so nothing was done (the check only
asked that nothing was lost). Run once, after all fixes. See `audio.json`. No physical microphone or speaker was used.

## Journeys
1-9 and 11: `app/docketd/tests/mnemosyne` against a real daemon; model replies scripted. 10: two isolation tests. 12: the
record viewer compared with memory, and a task result kept and recalled after restart (`tests/nexus`).
Real-model coverage of journeys is only what the development and held-out sets contain.

## Existing failures carried forward
M9.1 native 2/9 (original) and 7/9 manual remain as recorded. Its three defects are addressed in code; on the model the
fabricated-risk and return-to-record cases passed once each.
