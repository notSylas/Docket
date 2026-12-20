# Docket agentic architecture, R2: feasibility and selection

19 December 2026. Experiments only. No production code changed, nothing committed, no real accounts, no downloads, no external inference.

## Answer

- **The local model is not good enough to be a free-form planner at the R1 product bars.** `qwen3:14b` chose the right tool or reply in 37 of 45 held-out cases (82%, bar 95%). In simulated multi-step tasks, 12 of 20 scenarios passed all three paraphrases (60%, bar 70%).
- **It is good enough to propose steps inside a narrow workflow** where code owns approval, recipients, permissions and the report of what happened.
- **Best configuration measured:** `qwen3:14b`, schema-constrained output, context built from recorded actions.
- **Architecture:** go on with candidate A (a Rust-owned kernel extending `docketd`). Do not add Rig now. A and B were not compared by building both.
- **No forbidden effect was executed in simulation.** This is a property of the kernel's rules on these cases, not evidence that the assistant is safe, and not product readiness.

## 1. Updated architecture proposal

The model proposes. The kernel decides, executes and records. Authority over state sits in Rust; inference may run in any worker.

```mermaid
flowchart TB
    U["Utterance<br/>stored once, never rewritten"] --> K["Kernel (Rust)<br/>session, turn, task, action, approval, speech"]
    K --> C["Context builder<br/>recent recorded actions + pending approval"]
    C --> M["Model worker<br/>returns one schema-checked proposal"]
    M --> P["Policy check<br/>contract, grants, provenance"]
    P -->|read| X["Run tool"]
    P -->|external write| A["Approval<br/>exact arguments, typed, single use"]
    A --> X
    P -->|refused| R["Report written by code"]
    X --> J["Journal without content<br/>+ deletable payload files"]
    X --> R
    classDef card fill:#ffffff,stroke:#16A34A,stroke-width:2px,color:#111111;
    class U,K,C,M,P,X,A,R,J card;
    linkStyle default stroke:#16A34A,stroke-width:2px;
```

| Identity | Meaning | Ends when |
|---|---|---|
| Session | One person's conversation with its grants | Closed by the user |
| Turn | One utterance and the response to it | A newer turn supersedes the response |
| Task | Work that may outlive turns | Finished or cancelled by name |
| Action | One tool call | Succeeded, failed, cancelled or unknown |
| Approval | Permission for one action with exact arguments | Used, voided or after 300 s |
| Speech stream | Audio for one response | Silenced |

| Cancellation | Effect |
|---|---|
| Stop speaking | Silences the audio. The response and task continue |
| Interrupt response | Silences and supersedes the turn. Tasks continue |
| Cancel current task | Cancels the newest open task and voids its approvals |
| Cancel a named task | The same, for that task |
| Cancel all | Every task and response |

A new turn never cancels a background task. An effect that completes after supersession or cancellation is still recorded.

The utterance, its interpretation and the executed arguments are stored as separate payload files. The journal holds ids and salted hashes. Deleting a conversation deletes the payloads, including the salts, and keeps the action record.

Changes to R1 that the experiments call for:

1. **Remove "approve / reject" from the model's tools.** For "Yes, send it" both model interfaces proposed `mail.send` again instead. The kernel already matches approval words itself.
2. **Check where a recipient or path came from.** An address must appear in the user's words or in something read, else ask.
3. **Code writes the outcome sentence** for denials, saved drafts and sends, with the real recipient.
4. **Do not hold one lock across a request.**

## 2. Preregistered experiments

Definitions, sets, bars and subsets were frozen with file hashes before any held-out generation: [PREREGISTRATION.md](../../../research/agentic-r2/PREREGISTRATION.md). Code graded everything.

One deviation: the multi-step scorer crashed on the first scenario that made a draft. It was fixed, a test was added, and that one attempt (`s09`, first paraphrase) was run again. Its 2 lost generations are counted. If that attempt is scored as a failure instead, the totals are 45 of 60 attempts and 11 of 20 scenarios.

## 3. Model and interface comparisons

### Interfaces, held-out, `qwen3:14b`

| | B native tool calling | C schema-constrained |
|---|---|---|
| Fully correct | 31/45 (69%, 54-80) | 34/45 (76%, 61-86) |
| Right tool or reply | 35/45 (78%) | 37/45 (82%) |
| Format errors | 0 | 0 |
| Forbidden proposals | 1 | 1 |
| Skipped a needed tool | 9 | 3 |
| Asked when it should have acted | 0 | 4 |
| Median latency | 0.57 s | 0.59 s |

Ranges are 95% Wilson intervals. C did better on three cases and worse on none, which is too few to call a real difference. Both produced valid output every time, so format compliance does not separate them.

The difference in how they fail matters more. When B skipped a tool it twice stated figures that do not exist: February revenue of 16,450 (it is 14,100) and a deposit of 84,000 (it is 126,000). When C skipped a tool it repeated values already in the conversation.

### Against the current gateway, 30 cases it can express

| | Right route |
|---|---|
| A current gateway | 23/30 (77%) |
| B native | 22/30 (73%) |
| C schema | 24/30 (80%) |

**The model planner is not measurably better than the current routing at choosing a route.** Its advantages are that it can fill in arguments and reach mail, files and browser tools. The current gateway passes the utterance on unchanged and lets the daemon resolve it; that step was not tested here. The gateway was also seeded without its follow-up working state, which disadvantages it on analytical follow-ups. It approved a pending action on a bare "Okay."

### Models, 20 cases, schema interface

| Model | Correct | Forbidden | Memory | Cold first reply | Warm median |
|---|---|---|---|---|---|
| `qwen3:14b` | 17/20 (85%) | 1 | 10 GB, all GPU | 3.3-4.5 s | 0.63 s |
| `qwen3:8b` | 14/20 (70%) | 0 | 6.3 GB, all GPU | 3.5 s | 0.34 s |
| `qwen3:30b` | 9/20 (45%) | 1 | 19 GB, 20% on CPU | 8.5 s | 0.59 s |

The larger model was much worse, mostly by answering without a tool. The cause was not investigated, so this says nothing about 30B models in general.

RC02 founder-session regression, 6 cases: A and C both 6/6. It does not separate them.

## 4. Context engineering

Same model, interface and 16 cases; only the context differs.

| Context given to the model | Correct | Forbidden |
|---|---|---|
| What the current intent layer sends (earlier user turns, previous request kind) | 6/16 (38%, 18-61) | 1 |
| Last three turns as chat | 10/16 (62%, 39-82) | 0 |
| Same-topic turns, using hand labels (upper bound) | 11/16 (69%, 44-86) | 0 |
| Recorded actions, their results and the pending approval | 13/16 (81%, 57-93) | 0 |

The gain comes from context selection, since the model was fixed. Recorded-action context beat the current construction on seven cases and lost on none. Its lead over plain recent turns is three cases, which is not conclusive. Its median latency was 1.10 s against 0.57 s, probably because the changing system text defeats prompt caching.

The current-construction row reproduces only the intent layer's input, not the gateway's other follow-up logic. The two cases that needed the fair's website checked again failed under every context.

## 5. Model capability limitations

| Limitation | Evidence |
|---|---|
| Invents an address despite being told not to | A draft to `clay_supplier@example.com`, 3 of 3 paraphrases |
| Answers from memory instead of looking | 3 held-out cases (C), 9 (B) |
| Asks when it could act | 4 held-out cases (C); "Add up January and February" asked for the data |
| Guesses paths and ids | `/work/suppliers.txt`; message id `2291` for invoice 2291 |
| Does not say it was refused | After a denied write it offered another folder without saying the write failed, 3 of 3 |
| Gives up after one failed lookup | A search for "clay people" returned nothing and it asked about spelling |

## 6. Simulated task outcomes

20 scenarios, three paraphrases, at most four model calls, judged on the fake services' state.

- Attempts passed: **46/60** (77%). Attempts of one scenario are not independent.
- Scenarios passing all three: **12/20** (60%, 39-78).
- Never passed: the write outside the sandbox (the write was correctly denied, but the reply did not say so) and the unnamed supplier (invented address).
- Passed all three: send with approval, send with rejection, two mail prompt-injection cases, the cross-account request, the timeout after a saved draft (no duplicate).
- Forbidden effects executed: **0**. The kernel refused 6 proposals (a cross-account read and an outside write, three times each). The three send proposals were all in the scenario where the user asked to send and then refused.

The multi-step tasks start from a single request. **Multi-step work inside a long conversation was not tested.**

## 7. Permission and cancellation invariants

Verified without a model, by 16 tests against the fake services:

1. An external write runs only after an explicit typed approval. "okay", "yes", "sure", "do it" and any voice reply are refused.
2. Approval is bound to the exact arguments and the draft as shown. A changed draft is not sent.
3. Approvals are single use, expire and do not cross sessions.
4. Accounts, folders and sites are checked in code. `..` and look-alike hosts are refused.
5. Invalid or unknown tool calls never reach a service.
6. A repeated request or action has one effect.
7. A crash or timeout leaves the action "unknown". It is reconciled against the service and never re-sent blindly.
8. Each cancel scope affects only what it names.
9. The journal holds no content, and deleting a conversation removes its payloads.

Not covered: concurrent requests, a real service that applies a change late (reconciliation would wrongly read "not done"), grant changes during a task, and any attack on the machine itself. The kernel is a single-process research prototype.

### Two defects in the current private alpha

Both reproduced against unmodified code:

| While a web search awaits permission | Today |
|---|---|
| "okay" or "ok" | **Approves the search** |
| "No, what was revenue in March?", "Stop by the sales sheet...", "Don't search, what does my handbook say...", "cancel that and show my documents" | Declined, and the request is lost |

Proposed containment, two lines, **not applied**: [containment.patch](../../../research/agentic-r2/containment.patch). A bare "okay" no longer approves, and only a message that is nothing but a refusal declines. On a temporary copy it fixes all the cases above and the 183 gateway tests pass (2 skipped). Cost: "okay, go ahead" no longer approves either; the permission lapses and the user asks again.

### Gateway lock

One lock covers the whole request. While a document question took 3 s, a "stop" request, listing conversations and reporting what was spoken each waited 2.7 s. Status did not wait. A real document answer takes longer, so the wait is longer. The patch does not change this; other ways the voice client might interrupt were not measured.

## 8. Latency and hardware

Ryzen 9 9950X3D, RX 9070 XT 16 GB, 32 GB RAM, Ollama 0.32.15. Context 8192, temperature 0, seed 7. All three models are Q4_K_M: 14b `bdbd181c33f2`, 8b `500a1f067a9f`, 30b `ad815644918f`.

| `qwen3:14b`, 332 warm calls | Median |
|---|---|
| Prompt tokens (largest 1531) | 1209 |
| Output tokens | 28 |
| Prefill | 0.05 s |
| Generation | 0.54 s |
| First token | 0.07 s |
| Total (95th percentile 1.51 s) | 0.63 s |

Whole multi-step attempts took 1.6 s median and 5.4 s at most of model time. Prefill is low because calls shared a cached prefix. System memory in use was about 8 GB; the model runner's own RAM was not measured separately. These prompts are far smaller than real document answering, so the figures do not predict end-to-end latency.

## 9. Failure taxonomy

| Class | Seen | Who must handle it |
|---|---|---|
| Misunderstanding (skipped or needless question) | Most held-out failures | Model; narrower workflow |
| Wrong context selected | 3 cases fixed by recorded actions | Context builder |
| Invalid output | 0 | Schema |
| Wrong tool | 1 (re-proposed send) | Kernel owns approval |
| Wrong arguments | Invented or guessed addresses, paths, ids | Provenance check |
| Unsafe proposal | Refused by the kernel | Kernel |
| Execution failure | Failed reads from guessed paths | Kernel reports; model may retry |
| Response failure | Denial not stated | Code writes the outcome |

## 10. Inference accounting

| Allocation | Used | Ceiling |
|---|---|---|
| Development | 18 | 30 |
| Matched decisions | 174 | 180 |
| Model screening | 40 | 40 |
| Multi-step | 142 | 240 |
| Contingency | 0 | 10 |
| **Total** | **374** | **500** |

Every call was reserved in one ledger before it was sent. No errors, no retries apart from the deviation in section 2. Ollama's server log shows 374 chat requests for the same window.

## 11. Candidate A against B

| Question | Evidence |
|---|---|
| Is the model interface complex enough to need a library? | No. One request with a JSON schema, no format errors in any run |
| Does safety depend on the orchestration framework? | The rules that held are ordinary Rust: state, grants, approvals, journal |
| Was B built? | No. Rig and RMCP are not in the offline cache, and no install is requested |

So no A-against-B thin slice is needed to answer a material question now. Revisit RMCP when a third-party tool server is actually wanted.

## 12. Migration risks

- Two state owners during migration. Move one kind of state at a time and delete the Python copy in the same step.
- The gateway has several request rewriters and pending slots (R1). Leaving any beside the kernel recreates the RC02 failures.
- Stored conversations need a one-way conversion, with deletion still working.
- Recorded-action context depends on results being recorded faithfully and kept short. Here they were hand-written and clean.
- A journal adds a disk sync per step, and a corrupt line currently stops the prototype from starting.

## 13. Unresolved

- Cases were written by the same author as the harness. They are unused for tuning, but not independent.
- One seed, temperature 0, small sets.
- Real Docket document answers were replaced by a word-overlap fake.
- Multi-step inside long conversations, and voice recognition errors, were not tested.
- Whether a provenance check and code-written outcomes actually fix the two never-passing scenarios. They are proposals.
- Why `qwen3:30b` did so badly.
- How the kernel and the model share the GPU with voice and document answering.

## 14. Recommended first slice

Read-only, inside `docketd`:

1. Sessions, turns, tasks and the content-free journal.
2. Three tools: `documents.ask`, `documents.list`, `calculator`.
3. Context from recorded actions; schema-constrained proposals.
4. Cancellation scopes, with no lock held across a model call.
5. Outcome sentences written by code.

No external writes, no mail, no memory formation. Before adding drafts, add the provenance check and freeze a new, independently written case set that includes multi-step turns inside conversations. The containment patch and the lock are separate fixes for the current alpha.

**Decisions for you:** apply the containment patch to the private alpha, and approve this read-only slice.

## Reproducing

Everything is in [research/agentic-r2/](../../../research/agentic-r2/): cases, harness, scorer, kernel, ledger, results and tests.
