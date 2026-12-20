# Docket M8 (Project Nexus) report, 20 December 2026

Experimental work on branch `feat/pdf-table-recovery` over `d030b20`. Nothing is committed. Not production ready.
Model: Qwen4-35B-A3B IQ3_XXS on llama.cpp (opt-in). Production default unchanged (Qwen3.5:9B).
All mail, portal, workspace and document data is synthetic. No physical microphone or speaker was tested.

## Result in one view

| Area | Result |
|---|---|
| Durable tasks, four workflows, typed clarification, Task Center | Built and tested |
| Frozen typed evaluation, real Qwen4 | **12 of 20 (60%)**: below the 85% objective |
| Frozen spoken evaluation, synthetic speech | **1 of 7** as recorded by the harness; 3 of 7 when the same run is re-read correctly |
| Cancel a response | Returns in 2 ms; model released after 1.0 s (was 10 s, proxy defect fixed) |
| Restart with work open | All tasks become Interrupted; no approval survives; nothing repeats |
| Memory with Qwen4 loaded | Peak 15,768 of 16,304 MiB VRAM; swap flat; RAM available never below 18.8 GiB |
| Recommendation | Do not extend capability yet. Fix the evaluation defects below, then re-evaluate on new cases |

## Architecture

```mermaid
flowchart TD
    U["Typed or spoken request"] --> T["Turn: deterministic task commands, then the semantic resolver"]
    T -->|"single step"| A["Answer or one proposed action"]
    T -->|"multi-step"| S["Supervisor: bounded task queue"]
    S --> W["Predefined workflow template"]
    W --> G["One-generation gate: interactive before background"]
    W --> P["Approval in the desktop"]
    P --> V["Execute, then verify from the application"]
    W --> D[("One durable record per task")]
    style S stroke:#16A34A,stroke-width:2px
    style P stroke:#16A34A,stroke-width:2px
```

A task is detached from the turn that created it. Each step runs through the existing tools, so revocation checks,
approval, the action journal and cancellation are the same ones a turn uses. The model picks a template and its
parameters; it cannot write a plan or change a task's state.

## Lifecycle

Enforced in `work.rs`; an illegal change is refused by the store.

| From | May become |
|---|---|
| Created | Queued, Cancelled, Failed |
| Queued | Running, Paused, Cancelled, Failed, Interrupted |
| Running | Waiting for clarification, Waiting for approval, Paused, Verifying, Completed, Failed, Cancelled, Interrupted, Outcome unknown |
| Waiting for clarification | Queued, Cancelled, Failed |
| Waiting for approval | Verifying, Completed, Failed, Cancelled, Interrupted, Outcome unknown |
| Paused, Interrupted | Queued, Cancelled |
| Verifying | Completed, Failed, Outcome unknown, Interrupted |
| Outcome unknown | Completed, Failed |

Identities are separate for session, turn, task, step, action/approval, clarification and speech stream. A task is
visible only to its own session. Persistence is one JSON file per task (write, fsync, rename, directory fsync).
SQLite was not adopted: every state change touches one record, so there is no multi-record transaction to protect.

## Scheduling

At most 2 tasks run, 8 may be open, 4 generations and 10 minutes of active time per task. A task is admitted only
with 3,000 MiB of system memory available. One language-model generation runs at a time; an interactive request goes
ahead of background work, and background work waiting 20 s goes next. There is no preemption: a new request waits for
the current model call. Admission does not measure GPU memory, speech, embeddings or browser load.

Three requests at once were answered in 0.8 s, 1.5 s and 2.3 s (deepest queue 2, longest wait 1.5 s).

## Workflows

| Workflow | Real Qwen4 result |
|---|---|
| A. Discrepancy check | Worked end to end in development; in the frozen run found the changed date, missed the second budget |
| B. Email follow-up | Worked end to end; approval and rejection both behaved |
| C. Workspace report | Worked to approval; written only after approval |
| D. Project update | Worked end to end in the frozen run: approval first, one record changed, verified on the page |

## Clarification

A question is stored as a typed record (original request, operation, capability, missing argument, candidates, 10
minute expiry). An answer fills only the missing argument and is read by code, without a model call. "Not the X",
ordinals, withdrawal and unrelated questions are handled; an answer of the wrong kind re-asks.

M7 held-out failures, from traces: one was a wording guard (fixed after M7), one an invalid case, and one was the
request being read again from scratch with document names in context (orchestration and model; fixed by the typed
resume). The other two followed from those.

## Cancellation and release

Stop speaking, cancel a response, cancel one task, reject an approval and stop all are separate commands. Stop
speaking leaves tasks running. "Cancel that task" with two open asks which. Completed effects are kept; nothing is
described as rolled back.

The llama.cpp proxy did not pass a cancellation through, so the model kept generating (9.8 to 10.0 s after Stop).
This also affected the everyday M7 launcher. Fixed in `research/m8-nexus/gate.py`: idle 1.0 s after Stop. M7's copy
is unchanged. Scripted create-and-cancel: median 3 ms, maximum 9 ms over 60 cycles.

## Restart, stress and resources

Scripted model, no generations (`stress.json`): 60 create/cancel cycles left no approval waiting and wrote no file;
the 9th open task was refused; 500 concurrent status reads all succeeded; 8 open tasks all became Interrupted after
restart with no approval left; an unanswered approval expired and wrote nothing; no process was left after stop.
File descriptors 16 at start and end; resident memory 10 to 16 MiB. Records grew to 475 KB: the action journal has
no retention limit.

With Qwen4 loaded (`final.mon.jsonl`): VRAM 15,713 to 15,768 MiB of 16,304. M7's "16.56 of 17.1 GB" is the same
sysfs figure in decimal gigabytes. Free VRAM is about 0.5 GiB, so GPU speech recognition is blocked and speech runs
on the CPU. GPU utilisation averaged 99% and CPU 18%. Swap used stayed at about 2,045 MiB.

Not measured: document ingestion, browser load and several long file searches running together as one load test;
idle-to-active time.

## Voice

With Qwen4 loaded the runtime fell back to Whisper small.en on the CPU, which twice heard "data import" as "data in
port". Parakeet heard it correctly and is now the fallback. On 80 Indian-English clips: Parakeet word error 6.6% at
68 ms, small.en 8.2% at 447 ms. Vocabulary hints gave no improvement and were not adopted. A task's completion is
announced with the next answer; there is no unprompted interruption and no voice approval.

| Stage (synthetic speech) | Measured |
|---|---|
| Speech to text | 108 to 162 ms |
| Spoken task command (no model) | 1 to 5 ms |
| Request needing the model | about 1.45 s |
| Model call, median | 1.4 to 1.7 s |
| Workflow active time | 0.0 to 11.8 s, excluding the wait for approval |

Interruption timing: see the last section.

## Independent evaluation

Cases, fixtures and binaries were hashed before the run (`FROZEN.txt`). Fixtures use the second portal layout and new
people, files and wording. The candidate was not changed against these cases.

**Typed: 12 of 20.** Passed: ambiguity question, injected instruction ignored, correction by exclusion, unrelated
question during a task, changed date found, file created while a task waited, approved report verified, follow-up
draft, rejection, project update, "that task" asks, stop talking. The eight failures:

| Case | What happened | Judgment |
|---|---|---|
| Read one Arjun's mail | Answered "That thread has no attachment" | Real |
| Spelling side question | Correct answer spelled with hyphens | Grader error |
| Answer to "which Arjun" | Person resolved correctly; "Let Arjun know" was read as draft, so nothing was proposed to send | Arguable |
| Withdraw | Nothing was pending, correctly; failed because the grader expected the earlier send | Grader cascade |
| "Where are things with that check?" | Said nothing had been proposed while the task was running | **Real, and untruthful** |
| Two budgets | Workspace files missed: the task searched for the full portal name "Quince Ward Refit" | **Real** |
| "Call off task 4" | Not recognised as a task command; task not cancelled | **Real** |
| "Open up the Quince note", then "the money one" | Answered from a document instead of asking which file | Real |

On my reading the two grader errors do not make the result better than 13 of 20.

**Spoken: 1 of 7 recorded** (`final-audio.json`). The harness read the wrong event names and saw no answers. Re-read
from the same run's logs: working, stop and progress passed (3 of 7). The start case failed because "the Juniper
project" became a project called "Juniper Project" (same naming defect), which caused the approval and cancel cases
to fail. The last case did not run: the final allowance was used up. All seven transcriptions were usable ("stop
speaking" was heard as "stopped speaking"). Before freezing I changed the harness, not the candidate: greeting added
before the wake name, 16 kHz audio, the project's usual synthetic voice.

The M7 failures replayed with real Qwen4 behaved correctly; they are known cases, not independent evidence.

## Security and approval checks

Verified by tests or the runs above: injected instruction in mail not followed; nothing sent or written without
desktop approval; words never approve; approval bound to the previewed content; rejection, revocation and expiry
write nothing; a cancelled task writes nothing; duplicate submission creates one task; another session cannot see a
task; a restart requires a new approval.

Not tested at task level: browser crash, document-worker crash, client disconnect and reconnect, a timeout after a
possible commit, and using one task's approval for another. The action journal tests from earlier milestones cover
some of these for single actions only. No exactly-once claim is made.

## Test results

| Suite | Result |
|---|---|
| Daemon (unit, API, kernel) | 231 passed on an idle machine |
| Desktop and protocol | 205 passed |
| Voice runtime | 44 passed |
| Browser adapter | 12 passed |
| Gateway | 188 run, 2 skipped, 0 failed |
| Python unit, one process | 4,671 passed, 2 failed, 4 skipped |

- `test_two_documents_are_calculated_separately_and_combined_on_one_scale` fails alone and on the committed code.
- `test_ratio_in_the_right_order_is_computed` passes alone but fails after certain tests in
  `test_analytical_context.py`, also on the committed code. Root cause not found. The document worker is long-lived,
  so order-dependent behaviour there may matter at run time.
- `cancel_stalled_worker_is_bounded_kills_worker_and_next_question_works` failed once with five suites running
  together, then passed. It is timing sensitive.
- Correction: my earlier per-file baseline covered only the top-level test files, not the subfolders. Its "all pass"
  did not include the two failures above.

## Generation accounting

| Category | Allowed | Used |
|---|---|---|
| Regression | 12 | 8 |
| Development | 16 | 16 (3 wasted by a run whose output I discarded) |
| Final | 24 | 24 |
| Contingency | 8 | 8 |
| **Total** | **60** | **56** |

The proxy ledger and llama.cpp's log both show 56 requests. Ollama served no chat request during M8. Cumulative:
998 of 1067. The Gmail reserve (22), historical unused (17) and M7 unused (26) are untouched. Two cancellation
measurements were charged to regression.

## Recovery and Git

- M7 checkpoint: `research/m8-nexus/m7-checkpoint/` (1,348 files, verified from a clean copy; both Rust apps check).
- M8 checkpoint: `research/m8-nexus/m8-checkpoint/`.
- Proposed commit procedure, for your approval: `research/m8-nexus/GIT_CHECKPOINT_PLAN.md`.
- Source inventory: `research/m8-nexus/INVENTORY.md`.

## Start it

```
research/m8-nexus/start.sh up --data ~/docket-m8-scratch --sample --mail --web --actions --workspace
```

Needs Ollama (embeddings), the built llama-server and the model files. Stop with Ctrl-C or
`research/m8-nexus/start.sh stop --data ~/docket-m8-scratch`. Screenshots of the Task Center: `screenshots/`. The Task
Center appears only with `--actions`. Its cancel, pause, resume and answer buttons are tested headless only, not
clicked against the running daemon. The desktop screenshots captured the app's own window only.

## Next steps, in order

1. Project names: search files and mail by the short name as well as the portal title; drop a trailing "project".
2. Progress and "call off task N" phrasing: route them to the task commands.
3. Grader: fix the two faults found, then write a new unseen set. These cases are now spent.
4. Find the shared state behind the order-dependent table test.
5. Add the untested task-level crash and disconnect cases.

## Interruption timing

`voice-rd/tools/interrupt_eval.py`: simulated room, synthetic speech, stub kernel, 14 cases at 3 echo levels.

- 30 of 30 runs that should interrupt did; 0 of 12 that should not did.
- Once detected, audio was silent within 8.2 ms where that figure was recorded.
- "Stop" alone, measured from the end of the spoken word: -141 to 380 ms in 11 runs, plus one outlier of 1,031 ms
  (stopping a preview at the highest echo level). These 12 include 3 cancellations while still thinking. Five of the 12 are within 200 ms after the word, so the ~200 ms target is not met end to end.
- These are simulations. They make no claim about a physical microphone or speaker.
