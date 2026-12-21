# Docket Private Alpha 01

Experimental. Candidate C settings (d030b20c), about 72% on a small diagnostic set, with known wrong and refused answers. Supervised testing only, never consequential decisions. Everything runs locally against a scratch library (default `~/docket-alpha-scratch`); the real library (`~/.local/share/docket`) is refused.

    tooling/launch/alpha.sh start                       # desktop + daemon + worker + KIVON gateway, private mode
    tooling/launch/alpha.sh voice                       # second terminal: voice companion (same daemon, same library)
    tooling/launch/alpha.sh start --mode connected      # opt in to web/weather (SearXNG, outbound queries logged)
    tooling/launch/alpha.sh type "question" ...         # typed, through the same gateway as voice
    tooling/launch/alpha.sh status | gens | stop        # `gens` = model generations the document worker has made

Walkthrough
1. `tooling/launch/alpha.sh start`. The window shows "Private alpha 01 - experimental" in the status bar.
2. Import: sidebar "Import" -> browse to `tooling/alpha/sample-docs/` (PDF, DOCX, CSV, XLSX), select all, import. Then "Library" lists them.
3. Ask (Assistant): "What was the Revenue (USD) for March in Harbor-Sales-2026.xlsx?", then "And April?", then "What is the notice period in the supplier agreement?". Click the [1] citation: the Evidence Inspector opens the original passage. Esc stops a running request.
4. Voice (needs your microphone and speakers): second terminal, `tooling/launch/alpha.sh voice`, say "Hey Kivon, what is the notice period in the supplier agreement?". The desktop status bar shows the real voice state (Listening, Transcribing, Thinking, Retrieving evidence, Speaking, Cancelled, Error, Idle) read from the voice companion's own event log. Only the validated answer is spoken. Keys in that terminal: m mute, x interrupt, q quit.
Fresh start: `rm -rf ~/docket-alpha-scratch`. Logs: `~/docket-alpha-scratch/.alpha/`. Generations log: `.alpha/generations.jsonl` (document worker; the KIVON router also makes one local model call per spoken/typed gateway turn).

## Voice retest (after the 2026-12-18 usability fixes)
Restart the alpha so the gateway picks up the fixes: `tooling/launch/alpha.sh stop && tooling/launch/alpha.sh start`, import the sample documents, then:

1. `tooling/launch/alpha.sh mic` - 3 s silence, then say a sentence; it prints a plain verdict and changes no system setting.
2. `tooling/launch/alpha.sh voice` (second terminal; it prints the library path and the document count).
3. Say: "Hey Kivon, what is the notice period in the supplier agreement?" in one breath. Expect no confirmation question.
4. Say "Hey Kivon", wait for "I'm listening", then ask. Also try asking again without the name.
5. To exercise clarification: ask something with a number that may be misheard; if asked "first or second", say "none is correct", "neither", "let me repeat" or "cancel" - each returns to listening without sending a question.

## Conversation retest (2026-12-18)
Restart so the gateway reloads (`tooling/launch/alpha.sh stop && tooling/launch/alpha.sh start`), import the sample documents, then in the voice terminal:

1. "Hey Kivon, what was the revenue in March?" then "And April?" (should answer 11200, no invented sentence, no confirmation).
2. "What is the difference between them?" - should say "April's revenue was 750 dollars higher than March's." The desktop shows the full calculation and citations.
3. Pause mid-question: "So, can you tell me now what is the ... (2-3 s) ... notice period in the supplier agreement?" - it should wait and take the whole sentence.

## Conversation upgrade (2026-12-18) - hands-on script
Restart (`tooling/launch/alpha.sh stop && tooling/launch/alpha.sh start`), import `tooling/alpha/sample-docs/`, then `tooling/launch/alpha.sh voice` in a second terminal
(options: `--proactivity off|low|balanced|high`, default low; `--barge-in` experimental; `--mic ID`).

1. "Hey Kivon, what was the revenue in March?"  - expect "Let me check."/"One moment." once, a short answer, "That's from the Harbor Sales spreadsheet." (no file name, no "X L S X").
2. "And April?"  - short answer, then (low) "I can also compare it with March." Say "yes" -> it gives the verified difference and speaks one sentence: "April's revenue was seven hundred fifty dollars higher than March's."
3. "What is the difference between them?"  - same sentence, full calculation and citations on screen under "Spoken: ...".
4. "Actually, I meant March." / "Compare those two." / "Say that again." / "Forget that."
5. Start a long request and speak over its thinking time ("Actually, never mind") - the pending request is cancelled (nothing is playing while it thinks, so the microphone is live).
6. Desktop: your spoken turns appear in the chat with the citations; Mute / Stop speaking buttons are in the status bar; type "And May?" - it uses the same conversation.
7. Voices: `services/voice/demo/listen_conversation.sh` (blind, 4 voices x 8 replies; do not open `samples/conversation_blind/KEY.json` first).

## Project Aurora (2026-12-18) - what changed and how to try it
Restart everything first (the new desktop and gateway are built by `start`):
`tooling/launch/alpha.sh stop && tooling/launch/alpha.sh start` (terminal 1; import `tooling/alpha/sample-docs/` once), then `tooling/launch/alpha.sh voice` (terminal 2) - or leave
terminal 2 alone and use **Voice: off -> Start listening** in the desktop (the Voice menu next to the Conversation menu above the chat).

New commands: `tooling/launch/alpha.sh voices [list|preview NAME|use NAME]` (hear and choose the voice, no model runs), `tooling/launch/alpha.sh diag`
(latencies, levels, wake results, confirmation reasons from the last voice session), `tooling/launch/alpha.sh voice --tts kokoro --voice af_heart`.

Try, in one conversation (typed or spoken; both now go through the same assistant and the same stored conversation):
1. "How much revenue did we generate in March?" / "And April?" / "What is the difference between these two months?"
2. "What's the percentage change between them?" (the engine gives the verified difference; the percentage is computed from its two cited values and shown as its own line)
3. "What else do you think would be useful to analyze?" -> suggestions from the columns it actually cited (costs, percentage, revenue less recorded costs); answer "the first one", "the costs one" or "yes".
4. "Actually, let's look at expenses instead." -> keeps March and April, uses the Costs column and says it is not literally "expenses".
5. "Let's go back to the agreement." / "Continue where we left off." / "Let me ask something else." (drops the analysis context) / "Forget that calculation."
6. Conversation menu: New conversation, switch, Rename, Delete (asks first). Close and reopen the app: the conversation is restored (stored under `.alpha/conversations/` in the scratch library: text and citation references only, no audio).
7. Speak: "Hey Kivon, how are you doing today?" must not ask you to confirm the name. While you talk, "Hearing (provisional): ..." appears above the box; the final transcript replaces it.


## Phase II test (needs you)
```
cd ~/Desktop/Rajdeep_Dev/Local_Agent
tooling/launch/alpha.sh stop && tooling/launch/alpha.sh start        # picks up the new gateway, runtime and app; the model is kept loaded (--no-warm to disable)
tooling/launch/alpha.sh voice --barge-in                  # headphones first; speakers are the real test of echo handling
```
1. Ask a document question, interrupt it by speaking (barge-in): does the reply stop, and are your first words kept? Then `tooling/launch/alpha.sh diag`.
2. Prose follow-ups: "What are the payment terms in the supplier agreement?", then "Are there any exceptions?", "What happens if we terminate early?", "What else should I investigate?", "Go back to the payment terms".
3. Reopen the app: the conversation shows "Spoken: ..." under each spoken answer, with "(stopped early)" if you interrupted it.
4. Unplug the microphone (or mute it at the sound server) for a few seconds: a red "Microphone: ..." line should appear and clear when audio returns.
5. Record yourself for later accuracy scoring (nothing is recorded until you run it): `services/voice/.venv-kivon/bin/python services/voice/tools/speech_samples.py record ~/kivon-samples --set indian`, then `... score ~/kivon-samples`.
6. `tooling/launch/alpha.sh prefs show` / `prefs clear` to inspect or reset the saved voice.
