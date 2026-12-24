# Q6 human acceptance checklist (PENDING: not performed)

Status of every item: PENDING. Automated and simulated results in Q6_VOICE_REPORT.md do not satisfy any of these. Use scratch data only (`kernel.sh up --sample`); never your own library or personal applications. Record result, date, tester, headset or speakers, room.

Setup: `tooling/launch/kernel.sh up --sample`, start listening; try with headset first, then laptop speakers.

1. [ ] Microphone selection: the intended device is listed and the level meter moves when you speak.
2. [ ] Wake: "Hey Kivon" starts a turn within about 1 s; five unrelated sentences of room talk do not.
3. [ ] Recognition: ask 10 sample-library questions in your normal accent; note misheard words (especially numbers and names).
4. [ ] Turn ending: pause mid-sentence for about 1 s ("total revenue for April to ... September"); it must not answer early. Note any premature cut-off.
5. [ ] Reply voice: George (or chosen voice) is intelligible, speed acceptable, no clipping at start, numbers read naturally.
6. [ ] Barge-in with headset: say "Stop" during a long reply; speech stops within about half a second and does not resume.
7. [ ] Barge-in on speakers (echo): the reply is not mistaken for you (no self-interruption over a full reply); "Stop" still works.
8. [ ] Name interrupt: "Hey Kivon, what is the deposit?" during a reply replaces it with the new answer.
9. [ ] Thinking-state cancel: ask a slow question and say "Stop"; no spoken answer follows.
10. [ ] Continuity: ask a question, then "and April?" or "what is the difference?"; the follow-up uses the earlier answer; the desktop shows the same conversation including voice turns.
11. [ ] Approval gate: a spoken request that would change anything must produce a preview and wait for approval in the desktop; saying "yes" aloud must not approve it.
12. [ ] Mute and sleep: instant mute (`m`) and "go to sleep" return to waiting for the wake phrase.
13. [ ] Ten-minute soak: no growth in latency, no stuck "HEARING YOU", no orphaned `docket-voice-rd` or server processes after quitting (`pgrep -af docket-voice-rd`).
14. [ ] Noise: with a TV or a second person speaking, no turns are sent from background speech.

Sign-off (owner): ______  Date: ______  Result: ______
