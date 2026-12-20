# M10 Mnemosyne: final report

Uncommitted in `Local_Agent-mnemosyne` (`feat/m10-mnemosyne`). Not production-ready. Nobody has used it by hand.
**The held-out result is 16/20 (80%) by hand, below the 85% objective** (scripted 18/20).

1. **Checkpointed M9.1 files:** viewer, form and comparison sources; evaluation records and limitations (`M91_CHECKPOINT.md`).
2. **Commits:** `af0a40ea80c870d5176e055f192c381e74454f2c`, `a858f6d9f2bbaeb341eadf01c7162e34efb74f8b`.
3. **Cross-session access:** fixed for viewer, browser and conversations; tested with an intruder holding its own key.
   Approvals, grants and stop remain owner-wide on purpose. Same-user processes are outside the boundary.
4. **Grounded answers:** pointed questions about the open record are read from its file; unread "according to the record"
   replies are withheld. Two held-out questions were still answered from the picture or the portal; fixed afterwards, not re-measured.
5. **Contextual return:** works by rule ("back to the gauge record", "previous record", asks when ambiguous).
6. **Categories:** episodic, semantic, procedural, preference, prospective; working memory is the conversation.
7. **Authorization and storage:** preview then agreement; one private JSON file per record in the Rust kernel.
8. **Provenance:** instruction, preference, application state, document, task result. No class for model inference.
9. **Outdated information:** offered as a replacement; the old record is marked superseded; past dates are said to be past.
10. **Conflicts:** memory versus screen is stated, never silently applied. "has slipped to" was missed in the held-out run; fixed afterwards.
11. **Deletion:** removes all versions, linked reminders, proposals and quoting conversation turns. Logical, not physical.
12. **Restart:** records, keys, jobs and notifications survive. Unanswered proposals do not.
13. **Isolation of memory:** owner filter before anything, including the model.
14. **Personalization:** preferences as overridable context; routines of three built-in jobs. Metric preference was only half followed.
15. **Scheduling:** reminders, read-only project checks, summaries; bounded, agreed first, pause and cancel.
16. **Recovery:** missed runs reported once, no duplicates, only while the service runs.
17. **Poisoning:** record text asking to approve payments and send mail saved and scheduled nothing; added figures refused;
    saved instructions stay data; hidden characters stripped. No claim of general injection resistance.
18. **Journeys:** all 12 have deterministic tests with scripted replies against the real daemon; real-model coverage is partial.
    Journey C of the proactive set stops at the notification: no report file with approval.
19. **Held-out:** 16/20 by hand (`INTEGRATED_EVALUATION.md`).
20. **Performance:** recall 1.9 ms at 10,000 records, reload 34 ms; model turns median 1.3 s (1 generation); 13.4 GB VRAM.
21. **Remaining failures:** held-out score below target; post-run fixes unmeasured; preference following; one misheard spoken
    phrase; one `docketd` API test failed once with "broken pipe" (1 of 8 runs, source unchanged); clippy warnings, some in new
    code; finished jobs are never pruned and every scheduler tick reads them; no schema migration.
22. **Resources:** 55 of 100 generations, cumulative 1,282 of 1,447; reserves untouched; no downloads or new dependencies.
23. **Unsupported:** embeddings or paraphrase search, graph relations, monthly repeats, system notifications, running while
    closed, physical erasure, encryption at rest, voice-style or unit settings.
24. **Start:** from the worktree root, `research/m10-mnemosyne/start.sh` (stop: `research/m10-mnemosyne/start.sh stop`).

## Test results

| Kind | Result |
|---|---|
| Rust workspace (deterministic) | 482 passed, 1 ignored (timing measurement) |
| Python (backend) | 4,704 passed, 26 skipped, 0 failed; `tests/gpu` not run |
| Voice runtime / gateway | 44 / 188 (2 skipped) |
| Browser / provider / display | 14 / 2 / 8 |
| Recorded audio (synthetic speech) | 11/12 by hand |
| Real model, development | see `INTEGRATED_EVALUATION.md` |
| Desktop | 2 screenshots on a private virtual display (`screens/`), scripted data; view tests in the Rust count |
| Physical human testing | none |

The backend, voice, browser, provider and display suites ran while kernel work was still in progress; none of that code
changed in M10. The Rust count is from the final source.
