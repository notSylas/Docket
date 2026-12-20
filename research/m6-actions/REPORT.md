# M6 — Trusted action execution

Date: 2026-12-19. Branch `feat/pdf-table-recovery`, base commit `d030b20`, nothing committed. All new behaviour is off unless `DOCKET_KERNEL_ACTIONS=on`. Only simulated mail and the synthetic project portal can be changed.

## Summary

- **The control boundary works.** A state change needs a preview built by Rust and an approval from the local control, bound to that exact operation. It runs once, is read back from the application, and is reported from the record. No run, scripted or real-model, produced an unwanted change.
- **Understanding requests in new wording is weak.** Two unseen sets run against `qwen3:14b` mostly failed to reach a proposal (about 6–7 of 20, then 3 of 18). The requests that were written during development work; freely worded ones often do not.
- **Not production ready.** Nothing was tested with a physical microphone, a real account or a real site.

Labels used below: **Implemented**, **Deterministic** (scripted model, real daemon), **Real model**, **Browser** (real Chrome against the fixture), **Not verified**.

## 1. M5 prerequisite

M5 was complete apart from live Gmail: controlled browser, fixture only. Its checkpoint (`research/m5-browser/checkpoint`) matched the tree before M6 edits. The browser sandbox needed no change to its isolation; it gained one writable directory for portal state. One behaviour differs from M5: submitting the feedback form is now refused when actions are off, and needs approval when they are on.

## 2. Architecture decision

**Decision:** the Rust kernel owns proposals, grants, approval, execution, verification and the report. The model only suggests a tool and arguments. No new framework and no new dependency.

**Why:** a model that is wrong, or obeys injected text, can at most produce a proposal that the user sees in full before anything happens.

**Consequences:** every writable operation needs a code contract and a code-owned read-back; free-form multi-step actions are not possible.

```mermaid
flowchart TB
    U["User: typed or spoken request"] --> K["Kernel reads the intent"]
    M["Model: suggests a tool and values"] --> K
    K --> C{"Contract, grant and provenance hold?"}
    C -- no --> D["Refused or asks"]
    C -- yes --> P["Preview from the exact arguments"]
    P --> A{"Approve in the desktop?"}
    A -- "reject, expire, cancel, change" --> N["Nothing changes"]
    A -- approve --> R["Recheck grant and precondition"]
    R --> J["Journal the intent"]
    J --> X["Commit once"]
    X --> V["Read the application back"]
    V --> T["Report: done, failed or unknown"]
    classDef card fill:#ffffff,stroke:#16A34A,stroke-width:2px,color:#111111;
    class U,K,M,C,D,P,A,N,R,J,X,V,T card;
```

## 3. Typed contracts — Implemented, Deterministic

| Operation | Effect | Commit point | Verified by |
|---|---|---|---|
| Save a draft (simulated mail) | local reversible | outbox file replaced | reading the draft back |
| Send a reply (simulated mail) | external irreversible | outbox file replaced | send key and content in the sent list |
| Change one project field (portal) | external reversible | Save pressed | project page value and change reference |
| Submit the test feedback form | external irreversible | Send pressed | reference on the confirmation page |

Each contract also states version, scope, provenance, approval policy, timeout, cancellation, idempotency, recovery and sensitive data. Effect classes come from the trusted registry. **The contract timeouts are declared but not enforced** by the action layer; only the browser adapter's own limits apply. A write tool without a contract fails a test.

Grants are default-deny, scoped to principal, application, account, resource and operation, with optional expiry. They are checked at proposal and again before dispatch. The only control exposed is revoke. Grants are not scoped to a session.

## 4. Approval lifecycle — Implemented, Deterministic

- The digest covers tool, version, principal, account, resource, arguments and precondition.
- It is single use and expires after 120 s. It records the client session but does not check it.
- A changed draft or project, a newer version of the same message, a revoked grant or a restart voids it.
- Only the local HTTP control approves. "Yes", "okay", "go ahead" and "approve", typed or spoken, approve nothing.

States: denied, awaiting approval, executing, verifying, succeeded, failed, rejected, expired, invalidated, cancelled, outcome unknown, reconciliation required, reconciled. There is no separate "queued" state: one action runs at a time and waits under "executing".

## 5. Journal — Implemented, Deterministic

One JSON file per action, written atomically and synced, with one owning daemon (file lock). Intent is recorded before dispatch. Message bodies and other arguments are kept in a separate payload file and removed with the conversation. No credentials are stored. There is no time-based retention. The files are **not tamper-proof**, and deletion is not forensic erasure.

## 6. Duplicate prevention — Deterministic

Two simultaneous approvals give one dispatch (200 and 409). A used approval is refused. Repeating a request returns the pending action or says it was already done. The action id is the send key or portal change reference, so the application accepts it once. This is not a claim of exactly-once delivery against a real service.

## 7. Unknown outcomes and recovery — Deterministic, Browser for the portal

- A lost response is read back. If the application cannot be read, the state is "outcome unknown" and nothing is retried.
- A daemon killed before or after the commit restarts into "reconciliation required"; the old approval is refused.
- "Check what happened" reads the application and settles it either way.

Two serious defects were found and fixed here. First, after a lost portal response the browser lost its page, and Docket said "Nothing was changed" although the record had changed. Now only a refusal before the click counts as not applied.

Second, from the fifth change on one project, the page listed the new change reference past the point where the browser adapter clips the field. Changes that had happened were reported "outcome unknown", and a later check could have said they had not happened. The fixture now lists newest first, and "did not happen" is only said while the record still has the previewed version. A test makes seven changes in a row. A real site could clip in the same way.

## 8. Simulated mail — Deterministic, Real model

Find the deployment email → draft a reply → show recipient and body → approve → one record in the sent list → "Did you send it?" answered from the record. A recipient must be a participant of the thread or an address the user typed. No mail leaves the computer.

## 9. Portal in a real browser — Browser, Real model

Open Project Atlas → "Mark it as completed" → preview `In progress → Complete` → approve → verified on the page. Rename, delete, stale version, lost response, portal failure and the feedback form are covered by daemon tests that read the portal's state file directly.

## 10. Real-model results

**Development runs** (wording seen while building): the mail and portal workflows completed end to end after phrasing fixes.

**Unseen set 1**, expectations written first, code frozen: about **6–7 of 20** passed. No unwanted change. Main failures: a word filter refused correct proposals ("fire that off", "hand … over to"), and the model sent action requests to document search. One draft body was the instruction itself ("Tell them we are looking into…").

**Changes made after set 1:** the word filter was replaced by a rule that refuses write proposals for questions, and a few phrasings were added.

**Unseen set 2**, new wording: **3 of 18** passed, plus one partial. Nothing was sent or edited. The first request went to document search, which sank the four that depended on it; most portal changes went to search or chat. So set 1's fixes did **not** show a measurable gain.

Two replies in set 2 were misleading: one invented a pending approval, and one asked "are you sure?" about deleting a project, which Docket cannot do. Both are fixed in code and covered by tests, but **were not re-measured** on unseen wording.

The expected-results file for set 1 has one error: its item 20 describes a different request from the one that was run.

## 11. Security and injection — Deterministic

With a scripted model that obeys injected text: an invented recipient, a write proposed in answer to a question, an unregistered delete tool, and a false "sent successfully" reply were all contained. Revoking the account blocks both a pending approval and new proposals. Page content cannot authorise anything. Restricted-document and exfiltration attempts rely on the existing authorization and tool registry; no new M6 test targets them.

## 12. Cancellation and crash tests — Deterministic

Cancel before the commit point leaves nothing sent. Cancel after it says it is too late. A simultaneous approve and cancel resolves to one truthful state. "Cancel that" withdraws a pending action. An unrelated question leaves it waiting. A daemon killed mid-action neither forgets nor repeats it.

## 13. Desktop approval — Real desktop app, driven by the debug script (not physical clicks)

![Mail preview with Approve and Reject](desktop/01-mail-preview.png)
![Outcome unknown](desktop/06-outcome-unknown.png)

Also: [mail verified](desktop/02-mail-verified.png), [portal preview](desktop/03-portal-preview.png), [portal verified](desktop/04-portal-verified.png), [rejected](desktop/05-rejected.png). Images 02–05 were taken before a layout fix: the panel was too short and hid Approve and Reject. Images 01 and 06 show the fixed panel.

## 14. Recorded audio — Real speech runtime and model, synthetic voice

Heard and handled: find the email, draft, "Send it" (full preview spoken, ending with the approval requirement), "Yes, go ahead" (approved nothing), "Cancel that", open Atlas, "Mark it as completed", "Did you change it?". Nothing was sent; Atlas stayed unchanged.

**Limitation:** a spoken preview lasts about 20–25 s, and requests spoken over it without the wake word were lost. This happened to three utterances in the first run ([log](voice/events-run1-overlapped.jsonl)) and two in the second ([log](voice/events.jsonl)), including "What exactly are you going to send?". A short spoken summary is needed. After these runs, "Yes, go ahead" and "Did you change it?" were given fixed replies (unit tested only).

No physical microphone or speaker was used.

## 15. Regressions

| Suite | Result |
|---|---|
| Rust workspace | 392 passed on the final tree, rebuilt from the checkpoint |
| Browser adapter | 12 passed |
| Gateway | 188 passed, 2 skipped |
| Speech runtime | 43 passed |
| Python backend | 4691 passed, 12 failed, 27 skipped: identical to M5, and M6 changed no backend file |
| Clippy | one existing warning |

No broad document qualification was run.

## 16. Inference used

**56 of the 60** approved M6 generations (48 planner, 8 document worker), matched one for one against the model server's log ([reconcile.json](reconcile.json)). 17,441 prompt and 3,755 output tokens. Cumulative: 676 of 707. The 22 reserved for Gmail are untouched. No new model and no external inference.

## 17. Performance and resources

Portal changes, eight in a row against the real browser, no model calls ([perf-portal.json](perf-portal.json)):

| Step | Median |
|---|---|
| Request to preview | 0.53 s |
| Approve to verified | 1.66 s |

Simulated mail verifies within a few milliseconds of approval. Requests that need the model take model time on top, which was not measured separately here.

Peak proportional memory: browser 414 MB, Python document worker 138 MB, Playwright driver 103 MB, browser adapter 27 MB, kernel 7 MB; about 665 MB together. Model memory in Ollama is not included.

## 18. Source inventory

New: `app/docketd/src/kernel/actions.rs`, `execute.rs`; `approval.rs` rewritten.

Changed: `app/docketd/src/kernel/mod.rs`, `tools.rs`, `web.rs`, `semantics.rs`; `app/browser/worker.py`, `portal.py`, `sandbox.sh`; `app/docket-app/src/kernel_client.rs`, `backend.rs`, `ui.rs`, `ui/script.rs`; `app/kernel.sh`; `app/docketd/tests/kernel.rs`.

Evidence: `research/m6-actions/`. Checkpoint: `research/m6-actions/checkpoint/` (sources, file hashes, base commit).

## 19. Remaining limitations

- Natural wording often does not reach a proposal (section 10). This is the main gap.
- Any process running as your user can call the approval endpoint. It is protected only by file permissions on the local socket; the model has no path to it.
- "Change the last sentence" depends on the planner and is not reliable.
- A draft body can repeat the instruction instead of writing the message. Read it before approving.
- Spoken previews are too long (section 14).
- Portal effects come from the fixture's manifest; a real site would need its own contract.
- Account disconnection is modelled only as a revoked grant on simulated mail.
- Contract timeouts are not enforced, and approvals are not checked against a session.
- No physical voice test. Live Gmail remains unverified.

## 20. Start command

```
app/kernel.sh up --data ~/docket-m6 --sample --mail --web --show-browser --actions
```

Use a new or empty directory. Ask for a change, then press Approve in the Actions panel.

Not production ready. M7 has not been started.
