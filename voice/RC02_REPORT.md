# KIVON release candidate 02: report (2026-12-18)

**Status: experimental private candidate, ready for your microphone and speaker test.** It is not a qualified product. Nothing is committed. No microphone or loudspeaker was used and nobody has listened to the voices.

**Budget overrun:** counting router calls as the earlier ledger did, about **108 of the 100 Qwen generations** are used (an estimate). The overrun came from repeated simulated-conversation runs that I did not count as I went. Your own test will add more.

## 1. New functionality
- **Remove from Docket** (desktop Library, with a confirmation).
- A new voice engine, **Supertonic 3** (voices F1 and M1), and a speaking-rate slider.
- Provisional text while you speak now comes from a true streaming recogniser.
- KIVON no longer takes its own reply for your voice in the recorded test; "stop" and "never mind" silence it.
- Fewer robotic readings: currencies, fractions, times, dates, "per unit", version numbers.
- Plain questions about your library skip the routing model call.
- Citations from typed questions can be reopened again (this was broken in RC 01).

## 2. Document removal
Verified on the real daemon, worker and gateway, on a scratch library:

| Check | Result |
|---|---|
| Citation reopens before removal, refused after | pass |
| Not listed; other documents kept | pass |
| Restored conversation holds no figure | pass |
| No byte of the test figure under the data folder | pass |
| Asking again | "I don't know based on the available evidence." |
| After a restart | pass |
| Your original file | untouched |

Limits:
- This is not a forensic disk erase.
- Your own question stays in the conversation, and a conversation title can still name the subject.
- A file removed from a synced folder is put on that source's ignore list; restoring it means editing that list.
- The desktop button is covered by a test but I have not clicked it.

## 3. New voice models actually run
| Model | First audio (median) | Compute per second of speech | Memory | Outcome |
|---|---|---|---|---|
| Supertonic 3 F1 | 0.36 s | 0.09 s | 0.5 GB | **integrated, default** |
| Supertonic 3 M1 | 0.34 s | 0.09 s | 0.5 GB | **integrated** |
| Chatterbox Nano | 1.5 s | 0.5 s | 2.8 GB | too slow to start |
| Chatterbox Turbo | 3.6 s | 1.2 s | 3.7 GB | slower than speech |
| Kyutai TTS 1.6B | 1.2 s or more | 1.9 to 3.7 s | 4.4 GB | slower than speech |
| Pocket George (existing) | 0.08 s | 0.18 s | | kept as fallback |

All ran on the CPU, because the graphics memory is full with Qwen and Whisper. WhisperSpeech was not run: it ships only pickled checkpoints. NeuTTS is gated.

For Supertonic F1, an 85 s reply came back from Whisper with no dropped or repeated words, and first audio stayed near 0.35 s while Qwen was generating.

## 4. Speech selection
- **Recognition:** Whisper large-v3-turbo on the GPU gives the final text (unchanged).
- **Voices to choose between:** Supertonic F1, Supertonic M1, Pocket George. Samples are in `voice-rd/samples/rc_preview/<voice>/`. F1 is the default only so that you hear the new engine.

## 5. Streaming recognition
Nemotron Speech Streaming 0.6B, on the CPU, shows provisional text only; nothing acts on it. On 80 held-out Indian-English recordings:

| | Nemotron | Smaller candidate |
|---|---|---|
| Word error rate | 2.6% | 4.4% |
| Opening word kept | 79/80 | 76/80 |
| First words appear after | 0.6 s | 1.1 s |
| Shown words later changed | 0 | 0 |

It uses about 1 GB of memory. I did not find its licence file in the download; check the NVIDIA model licence before any distribution.

## 6. Latency
- Final text arrives about 0.5 s after the end-of-speech pause is detected, with a short acknowledgment about 0.5 s later if the answer is not ready.
- Inventory, "say that again", "stop": under 0.1 s after the text.
- Document answers: **about 5 to 9 s**, and 9 s or more on the first one. This is still the weakest point.
- Routing by rule instead of by model saves 1 to 3 s on plain library questions.

## 7. Interruption
Tested with a synthetic voice and a simulated linear echo, not a real room.

| Case | Talk-over mode |
|---|---|
| Its own reply reaching the microphone | ignored in the final runs |
| "Mm-hmm" | ignored |
| A question over a reply | interrupts |
| "Stop, never mind" | stops, says nothing more |
| Pause in the middle of a sentence | waits for the rest |

- **Talk-over is off by default.** By default the microphone is deaf while KIVON speaks, so anything you say then is lost: wait, or press Stop.
- With talk-over on, use headphones. The echo guard compares words, so it can also ignore you if you repeat KIVON's words over it.
- A stray "Thank you" after a reply was once answered "You're welcome", probably leftover echo.

## 8. Desktop
Microphone choice, start and stop, voice and preview, speaking rate, proactivity, mute, talk-over, conversations, private/connected status and document removal. The app starts and renders against the candidate (screenshot checked); 162 tests pass.

**Not built:** a task view. **Not verified:** clicking through the controls, and prevention of two voice processes.

## 9. Known defects and gaps
- Items in sections 6 and 7.
- Follow-ups, proactive suggestions and web follow-ups were not re-exercised live; they rest on the automated tests.
- A crashed worker restarts and answers. A crashed gateway was not tested and has no automatic restart.
- Document reasoning is unchanged; the historical figure of about 72% is a diagnostic, not reliability.
- Tests: voice Python 175 (2 skipped), voice runtime 40, desktop 162, daemon 25 + 74, removal 6, all passing. One daemon import test failed once when all suites ran together and passed alone.
- Backend failures in code this work did not touch: 7 tests need the missing `pint` package, 1 module needs `hypothesis`, and 1 citation-grant and 1 table-recovery test fail.
- A data folder named `#` (dated 5 December) sits untracked at the repository root. I left it.

## 10. Resources (estimates)
- Downloads: about 10 GB of 30. Roughly 3 to 4 GB of that was a GPU build of PyTorch that pip pulled in by mistake; I uninstalled it.
- Added storage: about 8 GB of 60. Kyutai accounts for 5 GB (`voice-rd/models/kyutai-tts`, `voice-rd/.venv-kyutai`) and can be deleted.
- No paid or external AI services.

## 11. Start
```
app/kivon-rc.sh
```
Add `--mode connected` for web and weather.

## 12. Acceptance walkthrough (about 10 minutes, headphones on)
1. Start it. In the app choose **Voice: off**, then **Start listening**.
2. Say: "Hey Kivon, what documents do I have?"
3. "How much revenue did we make in March?" then "And April?" then "What is the difference?"
4. "Hey Kivon, what is the notice period in the ... (pause) ... supplier agreement?"
5. "Say that again."
6. In the voice menu try Supertonic F1, Supertonic M1 and Pocket George, and move the speed slider. **Pick one.**
7. Turn on talk-over, ask for the supplier agreement details, and interrupt with "Stop".
8. In Library, remove the Supplier Agreement. Reopen the conversation: the earlier answer should no longer show its contents. Ask the same question again: it should not know.
9. Close the app.

Please note which voice you prefer, any time it cut you off or heard itself, and any wait that felt too long.
