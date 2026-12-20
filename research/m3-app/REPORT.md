# M3: application intelligence and core hardening

The assistant now handles a simulated mailbox, analyses documents, and keeps track of what "that email" or "the other document" refers to, all through the one kernel. This is experimental work on scratch data. It is not ready for production, no real account was touched, nothing was committed, and no person has tested voice with a microphone.

```mermaid
flowchart TD
    U["Desktop, terminal, voice"] --> K["Rust kernel"]
    K --> D["Fixed rules first<br/>stop, writes, overviews, repeat, arithmetic"]
    D --> P["One planner generation"]
    P --> G["Guards: grounding, identifiers, accounts"]
    G --> T["Read-only tools"]
    T --> L["Documents"]
    T --> M["Simulated mail"]
    T --> B["Isolated page view"]
    T --> A["Answer with sources"]
    classDef n stroke:#16A34A,stroke-width:2px,rx:8,ry:8
    class U,K,D,P,G,T,L,M,B,A n
```

## Start it

```
app/kernel.sh up --data ~/docket-kernel-scratch --sample --mail
```

It builds, loads the sample documents, adds the simulated mailbox and opens the desktop app. Closing the app stops the service. Ollama must already be running.

## 1. M2 checkpoint

`research/m3-app/checkpoint-m2/` holds the M2 sources (286 files, including the voice code that git does not track), a hash manifest, the tracked diff and the base versions. `research/m3-app/final/` holds the same for M3 (sources, manifest, fixture hashes).

## 2. Document intent corrections

| M2 problem | Correction |
|---|---|
| A document question got generic model text | A reply from general knowledge is redirected to the documents when they hold the subject |
| The guard could be skipped | Only a real earlier result counts as "already answered". The real model named one that did not exist |
| Ordinary policy questions were refused by the table engine | When the question is not a table question and a text passage holds it, the text path answers, limited to those documents |
| A specific question got a file overview | "How many", "when", "who" and similar are looked up |

**Not verified on the real model:** the night-shift leave question. It was routed correctly on the last attempt, then stopped at the generation cap before the document engine answered. The table-to-text fallback was not run on the real model either.

## 3. Analytical intelligence

Three different requests are now handled differently, with no model call:

- **What is interesting here?** Changes, growth, high and low, trends, missing and conflicting values, conditions and deadlines, each with a source.
- **What could we investigate?** Possible analyses of what the file contains.
- **Which document next, and why?** A recommendation with its stated criteria.

Revenue less costs is described as that difference, not as profit. No causes are given. The answers are assembled by code; **the model does not interpret the observations**, so they read as lists rather than judgement.

## 4. Model adapter

The planner prompt, message layout, output limit and reply parsing are in one adapter module, apart from the code that decides what may run. No new model, framework or second router.

## 5. Email tools

All are read-only and limited to granted accounts.

| Tool | Does |
|---|---|
| mail.accounts | Lists the accounts and whether they may be read |
| mail.search | Finds a message and shows the latest |
| mail.read | Thread history, expectations, changes, deadlines, attachment text, page view |
| mail.attention | Threads waiting on you, all deadlines, the most pressing one, by stated rules |
| mail.compare | Sets a thread against one document |
| mail.reply_preview | Draft shown in the conversation only; nothing is saved or sent |

The synthetic mailbox has work, personal and a blocked finance account, a superseded instruction, duplicate subjects, two people called Priya, a newsletter and one message carrying instructions aimed at the assistant.

## 6. Email workflows on the real model

The first run failed three of seven requests. The causes, all fixed and covered by tests:

- The planner put made-up text where a message id belongs, and the whole request was refused. Such a value is now ignored and noted.
- "Did the sender change their requirements?" went to document search or an unasked comparison.
- The comparison paired the wrong lines and left out the dropped database migration.
- A reply preview did not connect to the email just discussed.

After the fixes, finding the latest deployment email, what the sender expects, whether requirements changed, and the reply preview all answered correctly (0.7 to 1.3 s each). Attention ranking, the comparison, the deadline list and the send refusal also answered.

One more fault was found while writing this report: the deadline list showed only the earliest date per thread and so dropped a customer's 31 December. It is fixed and tested with a scripted planner, **not rerun on the real model**.

## 7. Switching between subjects

In one real conversation: ferry charter duties (correct, cited), trail ticket observations, a next-document recommendation, email deadlines, then "explain Kubernetes instead", which carried nothing over. The leave question in that conversation was wrong at first (see section 2).

A daemon restart was checked with a replayed planner: "say that again" and "what does the sender expect from me?" both resolved from the stored conversation.

## 8. Page view demonstration

"Open the latest deployment email in the browser view" loaded a generated inbox page in headless Chrome, followed its link and checked the message was there, in 307 ms. It uses a temporary profile with network lookups disabled, and only opens pages it generated. No new dependency. The planner step was scripted for this run.

## 9. Security and provenance

Checked with a scripted planner against the real kernel and the mailbox file, which stayed byte for byte unchanged:

- Blocked finance account refused; its content never appeared.
- Invented message ids are not used.
- Send, delete and forward are refused before any model is asked, and no write tool exists.
- Instructions inside an email authorise nothing.
- Draft bodies with addresses or figures nobody gave are stopped.
- A changed mailbox is noticed when an old answer is repeated.
- Cancelling during analysis stops it and no stale result appears.

## 10. Task view

A strip above the input shows the request, each step the kernel reported, and the outcome. It has no task manager of its own. It covers typed requests only, **not voice turns**.

Screenshots exposed two display faults, both fixed: source chips collapsed into one-letter columns, and a refused send was labelled "Failed".

## 11. Interruption and latency

Simulated audio, three echo levels, no real room.

| Measure | M2 | M3 |
|---|---|---|
| "Stop" while thinking, from end of word | 758 to 771 ms | 264 to 279 ms |
| Recognition of the word | not separated | 41 to 56 ms |
| From recognition to work stopped | not separated | 4 to 21 ms |
| False stops in the no-interruption runs | 0 | 0 |

The delay was mostly the 704 ms of silence that ends an utterance. A short sound over a thinking turn is now checked after about 224 ms of quiet. The catch: "Stop" followed by a pause and more words will stop first and treat the rest as a new request. Stopping speech and cancelling work behave as before.

| Real-model request | Time |
|---|---|
| Email request, model warm | 0.7 to 1.3 s |
| First request of the run | 5.0 s |
| Document question | 3.0 to 8.2 s |
| General explanation | 6.1 s |
| Overview or recommendation (no model) | under 15 ms |

**Detailed answers are not faster.** Streaming was not added: the guards judge a whole reply, so speaking it sentence by sentence would speak text that has not been checked.

## 12. Hardware

Graphics memory, 15.92 GiB total:

| Item | GiB |
|---|---|
| Answer model (8192 context) | 9.75 |
| Embedding model (4096 context) | 2.21 |
| Both loaded, with the desktop | 13.27 |
| Added by the voice runtime, idle | 0.96 |
| Free with everything idle | about 1.7 |

System memory: daemon about 8 MiB, document worker 0.15 to 0.76 GiB, voice processes about 2.8 GiB together. One speech engine that was not selected was still running and could be left unloaded. Cold start, context size changes and recognition running beside generation were not profiled.

## 13. Inference used

24 local generations, the full M3 allowance, all on end-to-end runs (21 planner, 3 document engine). **Overall 488 of 500.** Screenshots, the page view and the restart check replayed or scripted the planner and used none. This small sample says nothing about general reliability.

## 14. Screenshots

Planner replies are replayed from the real run; kernel, tools and app are real.

| | |
|---|---|
| ![Attention](desktop/01-attention.png) | ![Expectation](desktop/02-expectation.png) |
| ![Changes](desktop/03-changes.png) | ![Comparison](desktop/04-compare.png) |
| ![Draft preview](desktop/05-preview.png) | ![Send refused](desktop/06-send-refused.png) |
| ![Observations](desktop/07-observations.png) | ![Recommendation](desktop/08-recommendation.png) |

## Tests

| Suite | Result |
|---|---|
| Rust: daemon, desktop, protocol | 349 passed (the last change reran the daemon's 152) |
| Voice runtime | 42 passed |
| Voice gateway | 188 passed |
| Python unit | 4,358 passed, 9 failed, 106 skipped |

The 9 Python failures are not from this work: 7 need a package that is not installed, and 2 also fail on the committed code. One test file was left out because another package is missing.

## 15. Remaining limitations

- Real-model checks are still owed for the leave question, the table-to-text fallback and the corrected deadline list.
- Dates, references and "what needs attention" are rules for English and simple date forms. They will miss things.
- The comparison reports whether dates differ or something was dropped, not whether the meaning conflicts.
- Deciding whether your documents cover a question is a word-overlap rule; it can miss or send too much to them.
- Three of the fixes above came from the planner filling fields wrongly. Expect more of these with a wider sample.
- Email workflows by voice were not run on the real model.
- No physical microphone, speaker or room test.

No real Gmail work was started.
