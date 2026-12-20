# M2: unified conversational intelligence

2026-12-19. Branch feat/pdf-table-recovery, nothing committed, no production default changed.

## Verdict

Desktop, terminal and voice now run on the one Rust-owned kernel path. The integrated path works in automated runs. It is **not ready to be called reliable**: real-model runs found wrong routing and weak answers, two fixes are proven only with a scripted model, and no person has used the microphone or speaker.

## 1. Architecture

```mermaid
flowchart TD
    T["Terminal"] --> P
    D["Desktop"] --> P
    V["Voice<br/>wake, recognition, speech"] --> P
    P["Kernel client protocol<br/>one current conversation"] --> K
    K["Authoritative turn<br/>stop, repeat, list, arithmetic without a model"] --> R
    R["Intent<br/>one planner generation"] --> A
    A["Authorized read-only action<br/>documents, calculator, recall"] --> O["Checked result or labelled model reply"]
    classDef card fill:#ffffff,stroke:#16A34A,stroke-width:2px,color:#111111
    class T,D,V,P,K,R,A,O card
```

A spoken turn and a typed turn land in the same stored conversation. Clients keep no authoritative history.

## 2. Legacy orchestration

| Component | State on the kernel path |
|---|---|
| Python KIVON gateway (intent, offers, context rewriting) | Bypassed. Kept for rollback |
| Runtime offers, replay, history, proactive suggestions | Disabled when the answerer owns the conversation |
| Recognition, wake phrase, echo cancellation, Pocket and Supertonic | Reused |
| Speech composer and number normaliser | Reused, two fixes (ordinals, calculations) |
| Python document engine | Unchanged in M2. Receives the question with no history |

Nothing was deleted. Once rollback is no longer wanted, the gateway's intent, offer and context code is not required.

Request text passes through: recognised transcript (raw kept) → wake phrase removed → kernel normalisation → planner's rewrite for document questions, accepted only if every added detail can be traced to something said.

## 3. Desktop

Driven by a debug hook that calls the same methods as the buttons. This is not physical input. Screenshots are in desktop/.

Exercised: startup, new conversation, typed requests, "say that again", opening a stored conversation with real document answers, voice and rate selection (reached the runtime as Pocket George, 1.20), voice start and stop, typing after voice, restart restoration, delete, typing with no conversation selected.

Found and fixed: after a restart the window showed "Voice: on" with no voice process. A terminated runtime never logs its end.

Not exercised in the window: a new document question (the generation cap was spent), Stop during a running answer, live captions.

## 4. Voice

Synthetic speech was fed through the real runtime, recognisers and speech output to the real daemon. No audio device was opened. Two spoken questions were recognised, answered without a model call and spoken in the desktop's conversation.

## 5. Context and semantics

- A self-contained request inherits nothing from earlier turns.
- Superseding, correcting and returning to a topic work from recorded actions.
- A very short, uncertain transcript gets a clarification question.
- A request that names a library document by its full name (two words or more) can no longer be answered from general knowledge.
- Stock closing offers are trimmed from model replies.

## 6. Evidence-safe replies

A follow-up about a checked figure quotes the recorded result after re-checking authorization and source version. A model reply carrying an unchecked figure or a copied phrase is replaced by the recorded result, or refused. The cost: document facts are quoted, not rephrased.

## 7. Cancellation

One real-model run, cancelled during document inference:

| Stage | Result |
|---|---|
| Old answer suppressed, cancel recorded | Stop replied in 30 ms |
| Worker | Exited, up again after 0.75 s |
| Inference | Ollama logged "cancel task" about 50 ms after the stop. The kernel itself still records inference as unverified |
| Next request | Answered in 1.2 s |

GPU busy percentage stayed near 100 with and without a running request, so it is not a usable signal.

## 8. Interruption (simulated room, synthetic voice)

27 runs at echo gains 0, 0.3 and 0.8.

- All 21 interrupt cases detected, no false interrupts, no old speech resumed.
- Silence 0.6 to 3.6 ms after detection. Relative to the end of the interrupting words, playback stopped between 1.1 s before and 0.24 s after.
- "Stop" while thinking took 0.76 s after the word ended (waits for end of speech). This misses the 200 ms objective.
- A question without the wake phrase over playback is not heard (0 of 3). That is half-duplex by design; barge-in stays experimental.
- Before the fix, "Stop" or a new request while thinking was lost in 6 of 6 runs.

## 9. RC02 replay (real model, 23 turns)

Document facts and figures matched the source files. The neural-network question after spreadsheet work inherited nothing.

| Turn | Result |
|---|---|
| 13, percentage increase | Refused. Fixed afterwards, proven by unit test only |
| 16, "anything interesting?" | Repeated the profit table; no observations. Open |
| 17, which document next and why | Listed documents; no reason. Open |
| 19, typed "timber." | Asked what was meant |

The cause of the original "timber" mishearing cannot be established: that audio was not retained.

## 10. Unseen conversation (real model, 10 turns, new documents)

| Result | Turns |
|---|---|
| Correct | Cancellation terms, June and July revenue, 17.31% increase, tides and example, return to the charter fee, repeat |
| **Wrong** | "What are the duties of the charterer and the owner in the ferry charter?" got generic model text (labelled unchecked). Fixed afterwards, proven with a scripted model only |
| **Failed** | Leave days with carry-over asked for clarification instead of reading the manual. Open |

## 11. Latency and hardware

| Operation | Measured |
|---|---|
| List, arithmetic, repeat | 2 to 5 ms in the kernel |
| Conversation reply | 0.9 to 5 s; detailed 8 to 13 s |
| Document answer | 2.2 to 9 s typical, one 15 s |
| First turn with the model not loaded | 4.1 s |
| End of speech to audible reply, deterministic | 1.3 and 1.8 s |

The 2 s conversation and 5 s document objectives are met only for shorter answers.

Video memory: 11.7 GB with qwen3:14b loaded, 13.0 GB with voice running. The embedding model adds about 2.4 GB, leaving under 2 GB of 17.1 GB. Voice processes used roughly 3.3 GB of system memory.

## 12. Sessions and retention

Conversations can be created, listed, switched, resumed after restart and deleted, and are isolated from each other. Bounds: 400 turns per conversation, 200 conversations, 1 MiB journal with one rotation. A damaged file is reported and never overwritten. Interrupted turns reopen as failed. Files are owner-only and **not encrypted**; deletion is ordinary file deletion, not forensic erasure.

## 13. Known defects

1. Questions about a document that do not name it can still be answered from general knowledge or met with a needless clarification.
2. **Leave days (M1 refusal).** Reading the code, this looks correctable: when a spreadsheet table is offered, a "no table operation fits" result is final, even if the question has nothing to do with it. That rule is deliberate and tested. A safe fix needs a text fallback that excludes spreadsheet rows, which is document-engine work; not done. The cause was not reproduced live.
3. The supplier-agreement filename fix was not re-run with the real model.
4. No real observations from tables, and no reasoned document recommendations.
5. Model prose is not streamed.
6. Calculator and repeat answers are labelled "Library response".
7. No rename in kernel mode.
8. Figure-provenance and context checks are heuristics.
9. Nothing has been tested by a person with a microphone and speaker.

## 14. Source inventory

INVENTORY.md lists files changed against the pre-M2 snapshot (m1-rollback.tar.gz) and the configuration. voice-rd is entirely untracked (29 GB including models and builds): do not add it wholesale. A stray "#/" database folder dated 2026-12-05 sits at the repository root; it was left alone.

Tests: docketd 38 unit, 74 API, 21 kernel; protocol 33; desktop 163; voice runtime 42; gateway 188 (2 skipped). Clippy is clean for docketd; the desktop has one older type-complexity warning.

The intermittent "broken pipe" in startup-recovery tests was a client writing headers and body separately to an endpoint that never reads the body. Reproduced 20 of 20 with a forced gap, fixed with a single write. It predates M1.

## 15. Inference

| Run | Generations |
|---|---|
| Smoke | 5 |
| RC02 replay | 29 |
| Unseen conversation | 13 |
| Cancellation | 3 |
| **M2 total** | **50 of 50** |

Overall 464 of 500; 36 unallocated. The log is generations.jsonl. Embedding calls and one model load with no prompt are not generations.

## 16. Start command

```sh
app/kernel.sh up --data ~/docket-kernel-scratch --sample
```

This starts the daemon and desktop; voice starts from the window's Voice menu. The sample library is imported only with `--sample`, and the daemon stops when the window closes.
