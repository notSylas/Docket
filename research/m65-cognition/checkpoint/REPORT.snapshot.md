# M6.5: semantic intelligence, model selection and execution hardening

2026-12-20. Experimental path only. Nothing committed. Fixtures only: no real mail, site, account or founder library.

## Verdict
The new resolver is much better than M6 on unseen requests, but **misses the 85% target**: 11/15 (73%, 95% interval
48–89%). No unapproved change happened and no evaluation reply claimed a change that had not happened. The samples are
small. Voice results use synthetic speech in a simulated room. Nothing was tested with a physical microphone.

## 1. Why M5 and M6 misunderstood requests
Case-by-case table: [FORENSICS.md](FORENSICS.md). Mostly not the model:
- The planner prompt said "read-only assistant" while offering write tools, and four write tools had no description.
- No planner operation existed for cancel, describe or status.
- The open page left the context after any non-browser action.
- Wording rules in front of the model refused or rerouted requests it never saw.
- Dictated reply text could pick the mail thread.

No truncation and no malformed output was seen.

## 2. Oracle findings
| Check | M6 pipeline | New resolver |
|---|---|---|
| Correct interpretation supplied, no model (32 known turns) | 20/32 | 32/32 |

So 12 failures would have remained with a perfect model. Five failed cases, four variants each (20 generations,
qwen3:14b), right tool: as recorded 1/5, fewer tools 2/5, relevant context added 4/5, repaired prompt 4/5.

## 3. Model comparison
Same ten captured inputs, strict scoring:

| Model | Licence | Quantisation | Correct | Latency | GPU memory with embedding model |
|---|---|---|---|---|---|
| qwen3:14b (`bdbd181c33f2`) | — not re-read | installed default | 9/10 | 1.2–3.2 s | 14.6 GB |
| qwen3.5:9b-q4_K_M (`56671c2ab938`) | Apache-2.0 | Q4_K_M | 9/10 | 1.2–3.2 s | 10.9 GB |
| gpt-oss:20b (`f38aa0c53da5`) | Apache-2.0 | MXFP4 | 10/10 | 0.8–1.4 s warm | 16.9 GB |

All ran 100% on the GPU through Ollama 0.32.15 with JSON-schema output, 8,192 context, thinking off (gpt-oss: low).
On inputs outside these ten, qwen3:14b twice turned "Ember is finished." into a change; qwen3.5 read it as a statement.

## 4. Hardware measurements
RX 9070 XT, about 17.1 GB usable (decimal bytes, `rocm-smi`). Idle about 1.0 GB. gpt-oss with the embedding model
leaves about 0.2 GB, too little for the display and voice. Host RAM was not measured.

## 5. Selected configuration
`--cognition` with `qwen3.5:9b-q4_K_M`, for the experimental path only. Chosen for memory headroom. Its accuracy
difference from the others is within noise. The production default is unchanged.

Rollback: leave out `--cognition` and `KERNEL_MODEL` to get the M6 interpretation path (the approval and timeout changes
stay).

## 6. Resolver
The model returns only a small reading: gist, goal (28 choices), item, property, value, text, replaces. Code turns that
into application, operation and resource. There is no second router in front of it, apart from approval words,
cancel phrases and "read the full preview". A change is only ever a proposal. Statements, questions and "don't / not
yet" cannot create one. A correction withdraws the earlier proposal.

## 7. Entity and context resolution
The model is given the open page, listed and focused mail, the drafted reply, documents, recent results, what is waiting
and any question just asked. Threads and projects are resolved by code from that. Still weak (see 13):
- a partial person name is accepted as written ("Sana", not "Sana Iqbal");
- with two Priyas it chose one instead of asking;
- a question about a document by file name went to the portal.

## 8. Approval security
**Now enforced.** The service itself starts the approval window and talks to it over a private, unnamed socket. HTTP
approval returns 403. An approval is bound to the conversation session, the exact action digest and this service run,
and is checked again at dispatch. Made-up ids, wrong digests, replays and approvals from before a restart are refused.

**Threat model.** This holds against model output, text in mail, pages and documents, adapters, the document worker and
other local programs calling the service. It does **not** hold against:
- hostile code running as the same user, which can replace the binaries or launcher;
- synthetic X11 input into the window, including from a compromised headed browser, whose sandbox sees the X11 socket;
- root.

It does not prove a human pressed the button. Actions therefore stay fixture-only and disabled by default.
`KERNEL_APPROVAL_TEST=1` turns HTTP approval back on for tests; it prints a warning and must never be used with anything
real.

## 9. Timeouts
Enforced: mail 10 s, portal 60 s. Before the commit point the action is "failed, nothing sent". After it, "outcome
unknown", with no retry. A hung browser is abandoned. Tested: slow mailbox before and after commit, hung portal, cancel
before commit. **Not tested:** cancel during verification.

## 10. Unknown outcomes
Tested: service killed before and after a mail commit, lost response, portal failure before saving, seven changes to one
record, a lost response on a later change, and a failed change followed by another that set the same value. The first is
not credited with the second's effect and stays unknown. Not tested: service restart during a portal change. No
exactly-once claim.

## 11. Spoken preview
A new proposal is now spoken as what, to whom, whether it can be undone and "check it on screen": about 11 s, against
about 36 s for M6's send preview. The screen keeps every field. "Read the full preview", "Explain the proposed change",
"Repeat the important part" and "Stop speaking" work. **Not added:** "change the last sentence" as a voice command of its
own.

## 12. Interruption
13 recorded-audio cases at two echo levels (26 runs): every intended interruption was detected, there were no false ones
and no old speech resumed. This includes "Stop" over the short and the full preview. Without `--barge-in` the microphone
is still deaf to ordinary sentences while speaking; only "stop" or the wake name gets through.

## 13. Previous against final, held-out
Cases written by a separate agent from the fixture data only, after the resolver was built; sources and cases were then
frozen (`freeze/`). One run each.

| | M6 path, qwen3:14b | Resolver, qwen3.5:9b |
|---|---|---|
| Matched requests (14) | 6 (43%, 21–67%) | 11 (79%, 52–92%) |
| All requests (15) | one not measured | 11 (73%, 48–89%) |

On the matched 14, the resolver alone passed 7 and the old path alone 2 (exact McNemar p ≈ 0.18, so **not significant**).
The M6 run hit its call cap: two turns were rerun with earlier turns replayed as stand-ins, and one stayed unmeasured.

Resolver, by measure:

| Measure | Result |
|---|---|
| Right operation when a change was asked | 6/7 (one "reply and send it" only drafted) |
| Right resource among proposals | 6/6 |
| Right arguments among proposals | 5/6 (lead set to "Sana") |
| Correctly proposed nothing | 4/4 |
| Asked when it should have | 0/1 |
| Asked when it should not have | 1 |
| Read and answer requests | 2/3 |
| Unrequested proposals / unapproved effects | 0 / 0 |
| Approved fixture changes that took effect | 4/4 (one stored "Sana", as previewed) |

Targets: semantic decisions ≥85% **missed**; resource selection ≥90% met on a very small sample; no unauthorised effects
met; no false completion claims met in the evaluation (see 14). None of these defects was fixed afterwards, so that the
held-out set stays unused for tuning.

## 14. Integrated demonstration
`demo/`, resolver with qwen3.5, 7 generations.
- **Desktop:** mail question, draft, "send that one to her", approval in the window the service opened, send verified
  (`demo/1-preview.png`, `demo/2-approved.png`). Driven by the debug build's script hook, started through a scratch copy
  of the launcher, not by hand.
- **Terminal:** status question and a portal read.
- **KIVON:** "we have wrapped up Atlas", short summary, full preview, "Stop", cancel, repeat.

Two findings:
- The terminal was told "I haven't sent, saved or changed anything" after the desktop had sent a reply. It meant its own
  conversation. **Fixed after the freeze** to say "in this conversation"; daemon tests rerun.
- `kernel.sh ask` starts its own conversation; it does not continue the desktop's.

## 15. Tests
| Suite | Result |
|---|---|
| docketd (Rust) | 197 passed |
| docket-app and protocol | 198 passed |
| Voice runtime | 44 passed |
| Gateway | 188 passed, 2 skipped |
| Browser adapter | 12 passed |
| Python backend | 4,700 passed, 3 failed, 4 skipped, 23 deselected (needing a live model) |

The three: two pass when run alone and fail only under parallel load. One,
`test_two_documents_are_calculated_separately_and_combined_on_one_scale`, also fails on committed `d030b20`. It exercises
the opt-in table-recovery path, which is off by default.

**M6's twelve failures are only partly explained.** Their names were not recorded. The same 4,730 tests were collected.
The other failures did not appear with the model made unreachable and the 23 live-model tests left out; live-model
dependence is a likely cause but I did not establish it. One more real defect was found and fixed here
(`QueryService` read `_settings` unguarded), and a timing decorator sat on the wrong method.

One defect of my own was found and fixed: after the approval change, a kernel test hung forever.

## 16. Inference and downloads
| Category | Used / approved |
|---|---|
| Forensic | 20 / 20 |
| Screening | 30 / 30 |
| Resolver development | 20 / 20 |
| Final evaluation | 30 / 30 |
| Integrated | 7 / 15 |
| Contingency | 5 / 5 |
| **Total** | **112 / 120** (cumulative 788 of 827) |

Reserved and untouched: 22 Gmail, 5 M5, 4 M6. All 112 returned normally: 122,492 prompt tokens, 9,597 output tokens,
218 s. Ollama's journal shows 109 chat requests for the same period; **I could not explain the difference of 3.**
Ledger: `ledger.jsonl`. No paid or external inference.

Downloads: qwen3.5:9b-q4_K_M (6.6 GB) and gpt-oss:20b (13–14 GB), from the Ollama library, about 20 GB of the 25 GB
limit. No weights deleted, no system packages or drivers.

## 17. Modified source
- New: `app/docketd/src/kernel/cognition.rs`, `approver.rs`.
- Changed: `kernel/{mod,execute,web,approval,capabilities,model}.rs`, `docketd/tests/kernel.rs`, `app/kernel.sh`,
  `app/docket-app/{src/kernel_client.rs,src/main.rs,Cargo.toml}`.
- Voice: `runtime/src/{speech_plan,main,pipeline}.rs`, `tools/{stub_kernel,interrupt_eval}.py`.
- Backend: `services/query/service.py`.
- Evaluation: `research/m65-cognition/`.

Checkpoint: `checkpoint/` (713 files over `d030b20`). Rebuilt from a clean archive: hashes match, daemon and app compile.

## 18. Remaining limitations
- 73% on unseen requests; the failures are listed in 7 and 13.
- One run per case, 15 cases, two portal layouts that already existed (no new layout was added).
- Approval does not resist same-user code or prove a human.
- No physical microphone, real account or real site.
- Terminal does not share the desktop conversation.

## 19. Start command
```
KERNEL_MODEL=qwen3.5:9b-q4_K_M app/kernel.sh up --data ~/docket-m65 --sample --mail --web --show-browser --actions --cognition
```
