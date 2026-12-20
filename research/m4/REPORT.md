# M4: personal application integration

Date: 2026-12-19. Branch `feat/pdf-table-recovery`, base commit `d030b20`. Nothing is committed, pushed or merged.

## Summary

- The Gmail read-only provider is built and integrated, and **off** unless the service is started with an OAuth client file.
- Gmail has only been tested against a **local stand-in**. No Google sign-in was started, no account was connected, and nothing here shows that it works with real Gmail.
- A spoken email conversation ran through the real voice pipeline, kernel and model with synthetic speech. No microphone or speaker was used.
- Testing on new documents and mail found defects that the earlier cases had hidden. Most are fixed. **Two wrong answers remain** (section 14).
- Generation use: **59 of 60**. Four of those came from the Python test run and bypassed the central cap (section 13).

## 1. Reproducible checkpoint

| Checkpoint | Contents | Verified |
|---|---|---|
| `research/m4/checkpoint-m3/` | M1–M3 as it stood before M4: sources, manifest, tracked diff, versions, model digests, rebuild steps | Rebuilt from the archive: manifest matched; `docketd`, `docket-app` and the voice runtime built offline |
| `research/m4/final/` | Sources after M4 (442 files) and SHA-256 manifest. Archive hash `46d06ffc…73fd4373df0` | Manifest written; **not** rebuilt from scratch again |

Excluded: model weights, virtual environments, credentials, recordings, private data, caches. The voice runtime also needs `voice-rd/build` (speexdsp, WebRTC, whisper.cpp), which is not in the archive.

## 2. Outstanding M3 corrections

| Case | Result on the real model |
|---|---|
| Deadline list includes the customer's 31 December | **Verified** |
| Latest deployment email, changed requirements, recommendation, topic change | **Verified** |
| Night-shift leave question | Now routed to the document and cited, but **the answer is wrong** (18 days; 6 may be carried over, so 24) |
| Table-to-text fallback | The leave question was answered from the text document with table files present |

A second set of documents and mail was then written (`research/m4/holdout/`): different people, dates and thread shapes. It is small and I wrote it, so it is **not** an independent generalization test. Once corrected, its cases are regression cases too.

| Found on the new set | Cause | State |
|---|---|---|
| A deposit request shown as "replaced" by a message that never mentioned it | Any new date replaced any older dated request from the same sender | Fixed, verified |
| "8 January" listed as ahead in "18 January instead of 8 January" | The given-up date was read as a date | Fixed, verified |
| Announced changes reported as "no change" | Only withdrawn requests counted | Fixed, verified |
| "Done and outstanding" repeated the change list or abstained | No such view | Added, verified. It quotes both sides and does not judge coverage |
| Email-to-plan comparison missed the budget and paired unrelated lines | Only deadline-like sentences were compared; months and subject words counted as matches | Fixed. The last subject-word fix is covered by a unit test only |
| "Box office figures" answered from the production plan | A partly named file was not recognised | Fixed, verified |
| Leave-style question (rest days) | Model reasoning in the document engine | **Not fixed** (answered 12; correct is 16) |

## 3. Provider interface

`MailProvider`: identities, search (paged, bounded, cancellable), thread, message. Failures are typed: not connected, expired, denied, rate limited, timeout, unavailable, malformed, not found, cancelled. The simulated mailbox and Gmail both implement it. A provider does not read intent, call the model or dispatch tools; the Rust kernel stays authoritative. If Gmail is selected but not connected, the request fails. It never falls back to the simulated mailbox.

## 4. Gmail adapter

- Scope: `gmail.readonly` only. Google classes it as a restricted scope. No send, draft, modify, delete, filter or settings-write operation exists in the code.
- Fixed Google endpoints; no redirects, no proxy, 10 s timeout, 4 MB response limit.
- A snapshot is **the 25 most recent threads plus up to 10 search matches**, at most 50 messages per thread. Answers say this is not the whole mailbox.
- Plain text is preferred; HTML is stripped. Images and links are never loaded. Attachments are listed by name and **never downloaded or opened**. Bodies that Gmail returns only by attachment id are not fetched.

## 5. Sign-in and credentials

- Installed-app flow: system browser, PKCE (S256), `state`, loopback listener on a random `127.0.0.1` port with a time limit.
- The granted scope must be exactly `gmail.readonly`, otherwise the token is revoked. An expected account can be named; a different one is revoked.
- **Tokens are held in memory only.** You sign in again after every restart. A system keyring (gnome-keyring) is running, but storing tokens there is not implemented: testing it would have written into your keyring.
- Disconnect drops the session, revokes the token and erases stored answers drawn from mail. A restart erases them too.
- The mailbox is not copied to disk. Until erased, conversation records hold answers and excerpts of up to 600 characters per cited message.
- Mail goes only to the local model. It is not sent to web search or any external inference.

## 6. Transport tests (local stand-in, no Google)

| Covered | Test in `app/docketd/tests/kernel.rs` |
|---|---|
| Off unless configured; nothing connects by itself | `gmail_is_off_unless_configured_and_nothing_connects_by_itself` |
| State, scope and account checks, refused consent | `sign_in_checks_state_scope_and_account` |
| Search, paging, thread order, partial results | `gmail_threads_are_searched_paged_read_in_order_and_reported_as_partial` |
| MIME and text bodies; nothing inside is opened | `gmail_message_bodies_are_text_and_nothing_in_them_is_opened` |
| Errors, permission denial, rate limit, expired token refreshed once | `gmail_failures_are_said_plainly_and_an_expired_token_is_refreshed_once` |
| Network timeout and cancellation | `a_slow_mail_service_times_out_and_can_be_cancelled` |
| Disconnect erases; a second account never sees the first's data | `disconnecting_erases_what_was_read_and_another_account_never_sees_it` |

All pass. **Missing-field responses are only partly covered.** How real Gmail paginates, rate-limits and formats messages is untested.

## 7. Account isolation and security

- Message and thread ids from the model are used only if an earlier result or your own words supplied them.
- Embedded instructions in mail are shown as content and are never listed as requests to you.
- Evidence is rechecked when an old answer is reopened; after disconnect it is gone.
- Reply previews are text on screen only. No Gmail draft is created.
- These are tests and code review by me, not an external security review.

## 8. Analytical answers

Answers separate "Read from the file" (stated values) from "Worked out from the file" (calculations), and say the files do not say why. A short model summary now sits on top. It is shown only if every number and month is in the observations and it adds no cause or judgement; otherwise the list stands alone.

> Seats Sold was highest in August (880) and lowest in October (690). Takings (GBP) dropped 21.59% from August to October, while Running Costs (GBP) rose 9.72%. Between September and October, Seats Sold fell 9.21% and Running Costs increased 6.04%.

The check cannot detect **omission or merging**. "Say that more simply" on the plan comparison gave "2,900 pounds instead of 2,400 pounds" (the second figure is the plan's, not the sender's earlier one) and dropped the 4 January acceptance date. The full result stays on screen above it.

## 9. Spoken email conversation

Synthetic speech through wake word, recognition, kernel, model, simulated mail and speech output. Scripts and event logs: `research/m4/voice/`.

| Spoken | First run | After fixes |
|---|---|---|
| Wake and find the email | Correct | Correct |
| "What does the sender expect from me?" | Not heard (my script spoke over the reply) | Correct |
| "When is the deadline?" | Asked "which email?" | Answered, but with **all** mail deadlines, not that thread's |
| "Say that more simply." | Repeated everything | Simplified the **bar-chart** answer from the first run; fixed afterwards, verified in typed form and by test, not re-spoken |
| Compare with the plan | Not heard (overlap) | Correct; stopped on "Stop." |
| "Stop." | Worked | Worked |
| "What is a bar chart?" | Correct | Not repeated |
| Reply preview | Correct text, but quoted an already-approved date and read out an email address | Both fixed; verified typed or by test, not re-spoken |

Spoken output now says "That's from your mail" in place of each subject and address. Without barge-in, speech during a reply is ignored except "Stop". No difference between typed and recognised text affected routing: all heard utterances were transcribed correctly, with synthetic speech.

## 10. Desktop

`research/m4/desktop/` (`montage.png`, and `02.png` for email-source inspection). The Mail button shows "Mail: simulated", "Mail: Gmail not connected" or the connected address. Its menu has provider choice, permission and retention text, and Connect/Disconnect.

These are **debug-hook runs** of the real window with the real model, not physical clicks. The Gmail states used a made-up client file and Connect was never pressed, so the waiting and connected states have not been seen on screen.

Fixed on the way: reloaded conversations lost their source excerpts, for documents as well as mail.

## 11. Latency

| Measure | Result |
|---|---|
| Typed mail requests | 0.7–1.4 s |
| File observations with summary | 1.7–4.4 s |
| "Say that more simply" | 3.3 s |
| General-knowledge answer | 2.5–5.2 s |
| Voice: end of speech to first audible words | about 1.7–2.4 s, including about 0.7 s of silence before the turn is submitted |
| Stop during speech (stand-in kernel, recorded audio) | Stopped 73 ms before the recorded word ended; 1 ms from detection to silence |
| Stop while thinking (same method) | 258 ms after the word ended |
| "How many days…" document question | **39–42 s** |

The slow case is one generation with thinking turned on in the document engine, not cold load or repeated calls. I did not change it: that is the frozen engine, and the thinking did not make the answer right. Other detailed responses were not profiled further.

## 12. Dependencies and tests

| Suite | Result |
|---|---|
| Rust workspace (`app/`) | 364 passed |
| Voice runtime | 42 passed |
| Voice gateway | 188 passed |
| Python unit tests | 4,673 passed, 3 failed, 1 skipped |
| Clippy | 1 warning, from before M4 |

- **The 7 missing-dependency failures** were `pint` and `hypothesis`. Both are declared extras in `backend/pyproject.toml`; I installed the declared versions into `backend/.venv` only.
- **The 2 failures on committed code** are kept as known failures. `test_ask_without_scope_sink_value_has_none` builds the service without a setting the real constructor always sets. The combined-percentage test in `test_recovery_v2.py` expects a percentage that the part-to-whole guard now refuses on purpose.
- **The third failure** is flaky: the test looks for "20" and a random chunk id contained it.
- New Rust dependencies, added from the local cache: `ureq` 3.4.2, `ring` 0.17, `base64` 0.22.

## 13. Inference use

| Allocation | Ceiling | Used |
|---|---|---|
| M3 regressions | 12 | 9 |
| Application intelligence and corrections | 18 | 21 |
| Spoken workflows | 10 | 10 |
| Final verification, including screenshots | 15 | 15 |
| Contingency | 5 | 3 (the overrun on line 2) + 4 uncounted |
| **Total** | **60** | **59** |

- Ollama's log shows 59 successful calls (and one "not found"). The ledger, `research/m4/generations.jsonl`, has 55.
- The other 4 came from the Python unit suite, which calls the real Ollama in places and is outside the ledger. **The ceiling was therefore not enforced on every call.** Future test runs should point `OLLAMA_HOST` at a closed port.
- Contingency use was 7 against 5. The overall ceiling held.
- Cumulative: 488 + 59 = **547 of 548**.

## 14. Remaining defects

1. **Carry-over questions are answered wrongly** (both document sets), and slowly.
2. **"When does the print house need the files?" was answered from the production plan** (5 February, the print date). The email says 12 January. It was stated with confidence.
3. "When is the deadline?" after opening a thread can list all mail deadlines.
4. The model summary and "simply" rewording can drop or merge points.
5. Deadline lists still include items you have already dealt with.
6. Comparison pairs by shared words; it does not judge whether figures such as budgets agree.
7. Deadline, request and change detection are English rules.
8. Gmail: untested against Google, sign-in lasts only until restart, partial snapshot, no attachment content.
9. Three Python test failures (section 12).

## 15. Startup command

```
app/kernel.sh up --sample --mail
```

This builds, starts the service with sample documents and the simulated mailbox, and opens the desktop. Gmail stays off.

## 16. Authorizing a test Gmail account (later, by you)

Use a **dedicated test account** with made-up mail.

1. Signed in as the test account, create a Google Cloud project.
2. Enable the Gmail API.
3. In the Google Auth platform settings, set up the consent screen and add only the `gmail.readonly` scope. Google's documentation describes a "Personal" option (only the creating account may use it: no verification and no 7-day expiry). If it is not offered, choose External, leave it in Testing and add the test account as a test user; sign-ins then expire after 7 days.
4. Create an OAuth client of type **Desktop app** and download its JSON file.
5. Keep that file outside the repository and the data folder, readable only by you.
6. Start:
   ```
   app/kernel.sh up --data ~/docket-gmail-test --gmail-client <path to the JSON> --gmail-account <test address>
   ```
7. In the desktop, choose the **Mail** button, then **Gmail, read only**, then **Connect a Gmail account…**. Consent in the browser that opens.
8. Check the button shows the test address. Try: find an email, what the sender wants, deadlines, a reply preview.
9. Choose **Disconnect and erase mail answers**. Optionally remove the app's access in the Google account's security settings.

Distributing this to other people would need Google's verification for a restricted scope, and possibly a security assessment.

## Next decision for you

Whether to authorize a limited, real, read-only test with a dedicated test account using the steps above.
