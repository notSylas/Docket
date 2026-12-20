# M8.5: why M8 tasks failed

Traced from the M8 frozen proposals and runtime traces. Known cases are regression material, not new evaluation cases.

| Failure in M8 | Origin | Cause | Correction |
|---|---|---|---|
| "What has Arjun sent over?" answered "That thread has no attachment." | Model, unguarded by Docket | The model asked for the attachment; the code trusted it | `capabilities.rs`: with no attachment and no file asked for, the latest message is given |
| "Where are things with that check?" answered "I haven't proposed any change" | Docket | `describe_pending` never consulted the task supervisor | `taskchat.rs::task_instead` |
| "Call off task 4." answered "Nothing is waiting" | Docket | Cancel verbs were limited; `cancel_pending` never looked at tasks | `taskchat.rs` |
| Missed files and budget conflict | Docket | Sources searched only under the full portal title | `alias.rs` |
| "Juniper project" task failed | Docket | The generic word stayed in the name | `alias::plain` |
| "Open up the Quince note" answered from a library document | Docket | A library name won without asking | `cognition.rs`: asks which is meant |
| "Let Arjun know ..." drafted instead of prepared to send | Model (safe: preview only) | Prompt did not say | Prompt sentence added |
| Two spoken and typed grading faults | Scoring | Evaluator | New cases graded on state |
| Spoken 1 of 7 recorded | Scoring, then cascade | Harness read wrong event names; later turns depended on earlier names | Harness fixed in M8 |

Found during M8.5:

| Failure | Origin | Cause | Correction |
|---|---|---|---|
| "I don't want number two after all" did not cancel task 2 | Docket | Only "task N" was read | Bare "number N" resolves to a task when nothing else is waiting |
| Two table tests failed (one only after other tests) | Dependency and test | `recognizers_number` sets decimal precision to 15 on import, so large ratios were refused. Separately, one test predated the part-to-whole rule | Import and parse run in a local decimal context; stale expectation updated |
