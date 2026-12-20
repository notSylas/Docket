# Renaissance Phase 2A: report

Branch `feat/renaissance-tauri`, worktree `Local_Agent-renaissance`, from `1e99b86` (M11). Nothing is committed.

## Start it

```
cd Local_Agent-renaissance
app/docket.sh start --demo --ui web --data /var/tmp/docket-renaissance
```

Ollama must be running. The first start builds, imports the sample files and takes about 20 seconds after the build.
Close the window to stop the service. Without `--ui web` the earlier egui window opens.

`--qwen4` can be added. Stop any other `--qwen4` session first: they share a port.

## Answers

1. **Connected to the daemon.** Typed conversation and follow-ups, lifecycle events as they happen, cancel, conversation
   history (open, new, delete), cited evidence, the document list, activity (memory, reminders, watches, notices, tasks,
   proposed actions), reject, native confirmation, runtime status and capabilities. The daemon streams lifecycle events;
   the answer text arrives whole, not word by word.
2. **Fidelity.** The approved stylesheet and orb are reused as they are, so layout, colour, type and motion match closely.
   Visible differences: the system font renders in place of Inter, the microphone is shown disabled, the suggestion chips
   are replaced by real history links, and the confirmation is a plain system dialog. See `screens/compare-design.png`.
3. **Interpretation paths corrected.** Forgetting by a question ("forget who handles …"), returning to a record ("back to
   the … record: …"), "set a reminder for <day>", watching a project named without the word "project", and two fallbacks
   that turned a reminder into a memory offer. Memory correction, watches and notices are now things the model can choose.
   The duplicate phrase handlers in front of the model were not consolidated beyond these.
4. **Regressions that now pass.** With the planner's replies replayed: C4–C9, I2–I4, J0–J1, H3. I6 (notices) passes only
   when the test supplies the new goal; the recorded reply chose mail. J5 had no notice due. See `INTELLIGENCE_CHANGES.md`.
5. **Native confirmation.** It held against every attempt tried: no approve command exists for the page, forged and
   malformed ids were refused, an immediate click did nothing, a second dialog was refused, a replay was refused, and the
   dialog withdrew itself when the action changed. This is not proof of comprehensive security; see `SECURITY_RESULTS.md`.
6. **Overhead against egui.** Memory 490–525 MiB against 88 MiB. GPU memory about +350 MiB, about +600 MiB with a panel
   open, against +25 MiB. CPU while animating about 20% of one core against 0.3%; 2–3% with reduced motion or in the
   background. All of it is released on close.
7. **egui fallback.** Works: it launched through the same launcher and its tests pass.
8. **Not connected.** Voice and microphone, importing and removing documents, correcting saved memory by button, the mail
   inbox, the application and record viewers.
9. **Command.** Above.

## Real model

16 generations on Qwen4. Reminder, correction, watch, notices, cited answers and one fresh subtraction were read correctly.
A fresh correction was missed, and draft-or-send was not reached. It also exposed a bug that refused every watch
confirmation; that is fixed and tested without the model.

## Confirmation

Typed text from the web window can no longer agree to anything. Memory and schedules now use the native dialog, with a
Confirm card in the conversation. See `SECURITY_RESULTS.md`.

## Not verified

- Wayland, a screen reader, live window resizing, physical voice.
- The graphics mitigation on the real window over many sessions.

## Checks

| Suite | Result |
|---|---|
| Daemon, app, protocol (Rust) | pass; one socket test in an unchanged file failed once and passed on rerun |
| Python | 4,696 passed, 27 skipped; 9 failures from splitting the run (two modules named `harness`), which pass alone |
| New regression and security tests | 9 daemon, 1 table |
| Window (Rust) / page | 6 / 4 pass |
| End to end, real daemon and worker, scripted model | pass at 1440×900, 800×700, 640×700 |
