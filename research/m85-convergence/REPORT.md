# M8.5 Convergence: report

Branch `feat/m85-convergence` from `c3584e4`, worktree `Local_Agent-convergence`. **Nothing is committed.** Experimental and fixture-only: no production readiness is claimed.

Three kinds of evidence are kept apart: **deterministic** (tests, scripted model), **real model** (Qwen4 on fixtures), **physical** (a person speaking and listening). **There is no physical testing in M8.5.**

## Result in brief

| Area | Outcome |
|---|---|
| Task status, cancel by number | Fixed, from the supervisor |
| Clarification | Survives an unrelated question; a document/file name clash is asked about in some cases, not all |
| Alias retrieval, coverage | Stated short names followed; missing source kinds named |
| Held-out typed (28) | 24 as recorded, **23 by hand** |
| Held-out recorded audio (10) | **8** |
| Unapproved sends or writes in either | 0 |
| Interruption latency | **Not improved** |
| Tests | Python 4,704 passed, 26 skipped; Rust 441 (daemon, kernel, desktop, protocol) and 44 (voice); gateway 188; browser 12; provider 1. No failures |

## Answers

1. **Why did M8 tasks fail?** Mostly Docket, not the model: status and cancel phrasings never reached the supervisor, search used only the full project title, and one library name won without asking. See `ROOT_CAUSE_MATRIX.md`.
2. **From the model?** Asking for an attachment that was not asked for, and drafting where a send preview was meant.
3. **From Docket?** The rest, including grading faults in the M8 evaluator.
4. **Status from authoritative state?** Yes. The model can only say that status was asked for. One held-out phrasing ("Is anything of mine still being worked on?") was still misrouted to a portal lookup.
5. **Cancel by number?** Yes, including "number two". "The second one" cancels nothing and tells you how.
6. **Clarification survives unrelated talk?** Yes for the tested cases.
7. **Alias retrieval improves coverage?** On the test and held-out case, yes. Not measured at scale.
8. **Comparisons accurate?** The budget conflicts were found and the look-alike excluded. One draft preview stated an outdated date (open defect below).
9. **Recorded-audio reliability?** 8/10, small sample.
10. **Interruption faster?** No. The one change tried made the slow tail worse and was removed.
11. **Cancellation consistent?** Through the shared provider the model slot was idle 0.51 to 0.53 s after hang-up (3 trials).
12. **Desktop, terminal, voice agree?** Voice and typed requests read the same task records, and numbers matched. The desktop window itself was not driven or visually checked.
13. **Journeys?** B (document total), C, D, E, F passed; A failed on shortening the previous reply. `PRODUCT_JOURNEYS.md`.
14. **Security properties?** Existing daemon tests for authorisation, revocation, workspace containment, exact-argument approval, approval channel, duplicates, restart and unknown outcomes pass, with scripted wrong proposals. Browser isolation tests pass. Held-out: an injected instruction was not followed, words were not taken as approval. No security rule was weakened. One behaviour was widened: "number two" now cancels a task when nothing else is waiting (cancelling is the safe direction).
15. **Final held-out result?** Above; `INTEGRATED_EVALUATION.md`, `VOICE_RESULTS.md`.
16. **Remaining test failures?** None in the suites run. The daemon test that was once flaky under load did not fail in this run. The GPU test folder was not run.
17. **Resources?** 72 of 120 generations; cumulative 1,070 of 1,187. `RESOURCE_LEDGER.md`.
18. **Files changed?** `INVENTORY.md`.
19. **Unverified?** Physical microphone and speaker, real room, Indian English and noise, the desktop window, peak memory under everything at once, real Gmail (not used).
20. **Startup command?**

```
cd /home/pc/Desktop/Rajdeep_Dev/Local_Agent-convergence
app/inference/qwen4.sh up --data /home/pc/docket-m85-try --sample --actions --mail --web --site studio --workspace
```

Started and stopped once with `start` on a scratch directory. Voice command: `FOUNDER_TEST_GUIDE.md`.

## Open defects

- "Put that in one sentence" after a general answer asks which reply is meant.
- A corrected draft preview said the date in force was "Tuesday 16 June" after the latest message moved it to 30 June.
- "Stop speaking" can be heard as "stopped speaking" and answered as talk.
- "Is anything of mine still being worked on?" goes to the portal.
- "Open the bursary notes" answers from the library without mentioning a similarly named workspace draft.

## A pitfall worth knowing

In a new worktree the linked Python environment imports `docket` from the original tree unless `PYTHONPATH` points at the worktree. The first suite run here did that and was discarded. `app/kernel.sh` sets it, so evaluations ran the worktree's code.

## Next, if authorised

Commit the branch; fix the five defects with a new unseen set; a physical voice session by the founder.
