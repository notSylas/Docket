# M4 live integration verification (2026-12-19)

**Live Gmail has not been run.** No account has been authorized, so compatibility with Google's service is still unproven. Everything about Gmail below was checked against a local stand-in. Nothing is committed. This is not a production-readiness claim.

## 1. Inference accounting

- Four Python test generations had bypassed the cap. Fixed by a guard at the HTTP layer (`app/alpha/ledger.py`) that records a request **before** it is sent and refuses once the cap is reached.

| Entry point | How it is counted |
|---|---|
| Rust kernel | its own shared ledger |
| Document worker | guard |
| Voice runtime | reserves before its direct Ollama call |
| Gateway | counts, and marks the request so it is not counted twice |
| Tests | blocked from the model unless `DOCKET_LIVE_MODEL=1` with a ledger and cap |
| Evaluation and research scripts | guard, installed into the 10 project Python environments |

- **This changed those environments** (one `.pth` file each). Undo with `python3 app/alpha/guard.py remove`.
- Not covered: system Python outside those environments, `curl`, other programs.
- Reconciliation with Ollama's log: deterministic test runs served **0** requests. Over the whole window, 18 generations served and 18 matched. The ledger's one extra entry is an attempt that was refused. Ollama's one extra entry is an empty-prompt model load I made to measure memory.

## 2. Defects: causes and corrections

| Defect | Cause | Correction | Checked |
|---|---|---|---|
| Print house: 5 February instead of 12 January | The question went to documents only; mail was never read | When a "when is it needed or due" question names a mail correspondent, mail is checked too. If dates differ, both are shown and marked unresolved. Neither source automatically wins | Live model, simulated mail |
| "When is the deadline?" listed all mail | Deadline lists ignored the thread in hand | Resolves to that thread; asks which one if nothing is in hand | Live model, simulated mail |
| "Say that more simply" could drop facts | Free rewriting | Only quoted text is rewritten, line by line. A line is rejected if figures, months, weekdays, negations, conditions or obligation words change | Tests; 1 of 4 lines rewritten in one live run |
| Leave carry-over: wrong, about 40 s | "if" switched on long reasoning, which still did not apply the condition | For "how many … if …" questions: no long reasoning, and the base figure, change and result must be shown | Live: 18 + 6 = 24 in 6.3 s; three other cases correct |

Limits of these corrections:

- The mail cross-check is an English word rule. With Gmail, such a document question **sends a search built from your words to the test mailbox**.
- Simplification is very conservative and often leaves lines as written. The fact checks are word rules, not proof of meaning. The version that rewrites only quoted text was not run live on real mail.

## 3. Google setup

Exact steps, the synthetic mailbox and expected results: [GMAIL_TEST.md](GMAIL_TEST.md). Checked today against Google's Python quickstart, Gmail scopes, desktop OAuth, consent-screen and OAuth overview pages. One change from M4's instructions: the "Personal" audience option does not appear on those pages, so use External + Testing (7-day sign-in).

## 4. Live connection results

None. **Prerequisite:** a test account, its Desktop-app OAuth JSON, and you completing Connect and consent.

## 5. Typed and recorded-audio workflows

- Typed: thread follow-up, deadline, print house, leave and simplification ran with the real model and the **simulated** mailbox. Logs are the `corrections-*.jsonl` files here.
- Recorded audio: not run. It is meant to follow Gmail authorization, and its 10 generations are held back. No microphone or speaker testing is claimed.

## 6. Thread-specific context

Verified as in section 2. One observation: "Say that more simply" immediately after a daemon restart asked what to explain. My likely explanation is that the document worker was not ready to revalidate the earlier answer; this is not proven.

## 7. Security and account isolation

Two new defects found and fixed here:

1. **Disconnecting while an answer was being worded saved the mail text after erasure.** Reproduced by a test, then fixed: a turn that spans a disconnect is now stored and returned empty.
2. **A failed revocation looked like success.** The Mail menu now says Google did not confirm, and where to remove access.

Passing against the stand-in: read-only scope enforced (broader grants handed back), account mismatch refused, unknown ids refused, mail instructions treated as text, no drafts created, disconnect erases mail answers and a second account cannot see them.

Not established: the live behaviour of any of these; forensic erasure; an external review. The kernel has no public web tool and its page view is off for Gmail. The voice gateway's web search was not specifically tested with Gmail content.

## 8. Cancellation

- Cancelling stops the model call and prevents dispatch.
- A cancelled mail request returns within 0.5 s of cancel (stand-in). The HTTP call already sent to the service is **not aborted**; its result is discarded.
- Disconnect cancels a pending sign-in and refuses later reads. A read already in flight is likewise discarded, not aborted.

## 9. Remaining limitations

- Live Gmail untested. Sign-in lasts until restart, snapshot is partial, attachments are not read.
- Two known Python test failures: `test_citation_grants` (no-scope value) and `test_recovery_v2` (combined percentage).
- 4 skipped and 23 live-model/GPU tests were not run.
- If the library lacks a document, the answer can come from general knowledge, labelled unchecked.
- M4's other defects stand: dealt-with items remain in deadline lists, comparison pairs by shared words.

## 10. Resources

- **Generations:** 18 of the 40 proposed. I treated your sending the assignment as approval. Corrections used their 12 and **all 6 contingency**. The 12 for Gmail and 10 for voice are untouched. Cumulative **565 of 587**.
- **Tokens:** 7,382 prompt, 1,527 output.
- **Latency:** direct quantity answers 1.5–2.1 s; kernel turns 0.8–6.3 s; simplification 7.0 s.
- **Memory:** `qwen3:14b` 9.6 GB, fully on GPU (card reads 10.0 of 16.3 GB, including the desktop). Process memory of the daemon and worker was not measured.
- No downloads, no paid or external inference.

## 11. Reproduce and start

Checkpoint: `checkpoint/sources.tar.gz` (450 files, base `d030b20`), manifest beside it. Rebuilt from the archive: Rust workspace 370 passed. Voice needs the git-ignored `voice-rd/build` and `voice-rd/models` folders, which are not in the archive.

```
git archive $(cat checkpoint/BASE_COMMIT) | tar -x -C <empty dir>
tar -xzf checkpoint/sources.tar.gz -C <that dir>
```

| Suite | Result |
|---|---|
| Python | 4,671 passed, 2 known failures, 4 skipped |
| Rust workspace (docketd 50 + 74 + 48) | 370 passed |
| Voice runtime | 42 passed |
| Voice gateway | 188 passed |

Simulated demo: `app/kernel.sh up --sample --mail`. Gmail test: [GMAIL_TEST.md](GMAIL_TEST.md).
