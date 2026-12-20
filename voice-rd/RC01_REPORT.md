# KIVON Private Release Candidate 01 (2026-12-18)

Experimental. The document engine is the preserved Candidate C (`d030b20c`), about 72% strict on its last diagnostic screening.
It was not changed in this round. Open the cited source before relying on an answer.

## 1. Start

```
cd ~/Desktop/Rajdeep_Dev/Local_Agent
app/kivon-rc.sh
```

This runs a preflight, builds, starts the daemon, worker, gateway and desktop on its own scratch library
(`~/docket-kivon-rc1`) and imports four sample documents the first time. In the app: **Voice: off -> Start listening**.
Stop by closing the window. `app/kivon-rc.sh diag` prints what the last voice session heard and decided.

## 2-4. Speech models and why

| role | model | why |
|---|---|---|
| recognition | Whisper large-v3-turbo, q5, on the GPU (new) | about half the word errors of the old model on held-out Indian-English speech, 6x faster |
| fallback | Whisper small.en, CPU | used automatically when the GPU build, model or 1.7 GB of free GPU memory is missing |
| second opinion, previews, wake | Parakeet TDT 0.6B int8, CPU | unchanged; a different architecture, so disagreements are informative |
| speech (default) | Pocket TTS, voice George | first audio 83 ms and frees up 70 ms after an interrupt; the others take over 1.2 s |
| alternatives | Kokoro af_heart, Kitten Eleanor | selectable in the Voice menu; which sounds best is your call, I cannot listen |

No new model weights were downloaded. The quantised turbo file was made locally from weights already here.

## 5. Recognition results

CMU ARCTIC, five Indian-English speakers, 240 held-out sentences not used to choose the model. Word error rate:

| system | clean | 10 dB babble | 5 dB babble | time per clip |
|---|---|---|---|---|
| small.en CPU (old) | 2.8% | 5.6% | 14.1% | 0.43 s |
| **turbo q5 GPU (new)** | **1.6%** | **3.6%** | **7.4%** | **0.07 s** |

Negations kept: 15/15 for both. Turbo invents "Thank you." or "Okay." on pure noise; these are now dropped when the second
recogniser hears nothing (tested as a rule, not with live noise).
**Not measured:** numbers, dates and names on real speech (this corpus has almost none), spontaneous speech, your voice, your room.
To measure yours: `voice-rd/.venv-kivon/bin/python voice-rd/tools/speech_samples.py record ~/kivon-samples --set indian`.
Details: `results/stt_eval_dev.json`, `results/stt_eval_heldout.json`, `tools/stt_eval.py`.

## 6 and 13. Synthesis results and previews

Ten kinds of reply (greeting, fact, clarification, comparison, technical, apology, contract, observation, long, closing):

| voice | first audio (median) | real-time factor | next reply after interrupt | words dropped or changed |
|---|---|---|---|---|
| Pocket George | 83 ms | 0.18 | 70 ms | none flagged |
| Kokoro af_heart | 437 ms | 0.08 | 1.2 s | none flagged |
| Kitten Eleanor | 753 ms | 0.16 | 1.4 s | none flagged |

"None flagged" comes from re-transcribing the audio with two recognisers. It says nothing about naturalness.
Listen: `voice-rd/samples/rc_preview/<voice>/*.wav`, or **Voice menu -> Play a sample of this voice**.
Kitten was 6 dB louder than the others and is now turned down to match.

## 7. Latency, through the real runtime and engine

Measured on synthetic spoken questions, from the end of the audio. The pause the microphone waits for before deciding you
have finished is **not** included.

| step | measured | target |
|---|---|---|
| final transcript | 0.09-0.48 s | 1 s: met |
| first acknowledgment | 0.15-1.05 s | 1 s: met except once (1.05 s) |
| answer audio, simple document question | 2.6-5.5 s; 9.4 s for the first of a session | 5 s: often missed |
| computed difference | 2.9 s | 15 s: met |
| web question (connected) | 24 s | no target; slow |

## 8. Interruption and echo

Cancelled at each of recognition, retrieval, inference, computation, synthesis and playback: speaker silent in 38-48 ms,
daemon idle within 30 ms, no late output, next question worked. Echo cancellation was **not** retested this round; the earlier
simulated result stands (Speex keeps your words over the assistant; WebRTC garbles them). Barge-in with a person on real
speakers has never been tested and stays off unless you pass `--barge-in`.

## 9-11. What changed in behaviour

Fixed this round:
- **Revoked or lost sources were still usable.** The daemon lists them as `unavailable`, and the gateway kept them. Restored
  answers, conversation search, follow-up context and "say that again" now withhold them. Verified on the real path.
- A price question about your own documents was sent to web search. In private mode it now searches the library.
- "3.30 pm" is spoken as a time.
- Importing samples on a cold start was skipped, `stop` returned too early, and Ctrl-C did not exit `--no-app`.
- One unit test was calling the real model. The suite now runs with the model blocked (`tools/run_tests.py`).

Exercised and working: follow-ups ("And April?"), difference and percentage, "expenses" mapped to Costs and said so,
grounded suggestions, agreement and handbook questions, arithmetic, weather with "and tomorrow?", web answer with sources,
new/rename/search/switch/delete of conversations, restart restore, worker kill and gateway kill recovery.

Added to the desktop: voice preferences survive a restart, voice sample button, voice diagnostics, conversation search,
and the experimental label moved where it cannot be clipped. None of the menus was clicked by hand.

Memory: conversations (text and citation references, no audio), plus voice, microphone, proactivity and wake choice.
Proactivity is unchanged from Aurora: offers only, grounded in cited columns or passages, `off` to `high`.

## 12. Screenshot

`app/alpha/screenshots/09-rc01-conversation.png`, rendered by the debug app against the scratch services.

## 14. Resources

GPU: recogniser 1.3 GB beside Qwen3:14b (about 10 GB) and the embedder (2.4 GB); about 12 GB used of 16 with Qwen and the
recogniser loaded. Alternating Qwen and embedder calls showed no repeated reloading. About 4 GB RAM for speech processes.
Disk added: about 1.1 GB. Downloads: about 0.2 GB of speech data. Qwen generations: **51 of 100** (26 document worker,
20 router, 3 web summaries, 2 by the leaking test). Stability: 200 rounds of gateway operations, no failures, memory,
files and threads flat. That soak uses no inference and no audio.

## 15. Known limitations

- Deleting **one** imported file and re-indexing does not remove it from the library: it stays `ready`. This is existing
  Docket ingestion behaviour, not changed here.
- Document accuracy is unchanged from Candidate C.
- "Are there any exceptions?" answered that none are mentioned in the passage it read. That is not proof there are none.
- Not done from the brief: native streaming recognition (previews still re-decode a window), native speech-to-speech, new TTS
  candidates, speaking-rate control, adaptive endpointing, task view, response-length and wake-sensitivity settings,
  pronunciation list for Indian names, screenshot evidence, further arithmetic hardening, the G2 document fixes.
- The GPU recogniser is built for this card (`gfx1201`, ROCm 7.2.1). `voice-rd/setup-rc.sh build` rebuilds it.

## 16. Still needs you

1. Start voice from the desktop with your real microphone. No build has done this end to end.
2. Wake phrase, natural pauses, and recognition of your own numbers and names.
3. Speaker playback, and interrupting with `--barge-in` on headphones, then speakers.
4. Unplugging the microphone.
5. Which voice you prefer.

## 17. Changed files

- Runtime: `runtime/src/{engines,pipeline,docket,main,aecsim}.rs`
- Gateway and speech: `kivon/gateway.py`, `tools/speech_norm.py`
- Desktop: `app/docket-app/src/{alpha,ui}.rs`
- Launchers: `app/alpha.sh`, `app/kivon-rc.sh` (new)
- New: `setup-rc.sh`, `tools/{rc_manifest,stt_eval,tts_compare,rc_integration,run_tests}.py`,
  `tests/{test_source_authorization,test_private_routing}.py`, `RC_MANIFEST.json`
- Edited test: `tests/test_kivon.py`

Nothing is committed. Tests: 167 Python (2 skipped), 35 voice runtime, 161 desktop.

## 18-19. Ledger and manifest

`voice-rd/AURORA_LEDGER.md`; `voice-rd/RC_MANIFEST.json` (check with `voice-rd/setup-rc.sh verify`).

## 20. Acceptance walkthrough (15-20 minutes)

1. `app/kivon-rc.sh`, then **Voice -> Start listening**. Wait a few seconds.
2. "Hey Kivon, how much revenue did we make in March?" Then "And April?" (expect 10450 and 11200).
3. "What is the difference between these two months?" then "What's the percentage change?" (750 and 7.2%).
4. Say "Hey Kivon" alone, wait, then: "What is the notice period in the ... (pause) ... supplier agreement?" (45 days).
5. "Say that again." Then "Actually, let's look at expenses instead."
6. "What else would be useful to analyze?" and pick one.
7. "What is the price of a sourdough loaf?" (7.50 dollars) and "What does the handbook say about annual leave?" (18 days).
8. Ask something long, and while it is still thinking say "never mind".
9. In the Voice menu, stop listening, play each voice sample, choose one, start again.
10. Type a question, open the conversation menu, search "notice", close the app, reopen it.
11. Optional: restart with `app/kivon-rc.sh --mode connected` and ask for tomorrow's weather. Only public queries leave.

If something goes wrong: `app/kivon-rc.sh diag`, and the logs in `~/docket-kivon-rc1/.alpha/`.
