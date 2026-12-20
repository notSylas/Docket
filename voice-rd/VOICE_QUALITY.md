# Docket Live: voice quality and conversation recovery (R&D, 2026-12-16)

Follows the first human acceptance test (missed speech, poor voice, too many confirmations, CLI-like interaction).
**Not accepted yet:** no voice is chosen, and nothing here has been re-tested with a person speaking.

## Try it (scratch library, never your own)

    cd voice-rd
    ./runtime/target/release/docket-voice-rd devices
    ./runtime/target/release/docket-voice-rd mic --mic D07 --seconds 10 --keep sessions/mic/me   # speak while it runs
    demo/run.sh --hands-free --mic D07 --keep-audio sessions/mic/kept                            # m mutes, q quits
    demo/run.sh --mic D07                                                                        # push-to-talk fallback
    demo/listen.sh                                                                               # rate the voices, blind
    demo/record-set.sh D07 && .venv/bin/python -I bench/compare_stt.py recordings                # your accent, 25 lines

`--keep-audio` saves recordings of you locally; it is off unless you pass it. Fresh machine:
`bench/setup_voice_models.sh` (pinned downloads).

## 1. Missed speech

**Device and format were not the cause.** Through the runtime both microphones deliver 48 kHz, 512-sample callbacks at
about 94/s, no drops, xruns or clipping. Ambient noise is about -62 dBFS.

**A reproduced defect that matches the symptom:** the VAD's recurrent state was never reset. After loud speech it missed
quieter speech for a long time (`results/vad_state_check.txt`, 25 utterances per cell, 10 s of room noise between):

| Quiet speech level | Before | After the fix |
|---|---|---|
| -45 dBFS | 22/25 | 25/25 |
| -50 dBFS | 8/25 | 25/25 |
| -55 dBFS | 2/25 | 15/25 |

The state is now cleared at each push-to-talk start and after 1 s of quiet. Live check through a virtual microphone: a
-40 dBFS question was captured right after a loud one. **It is not proven that this caused your misses**: your session
logged no levels or audio. Every miss now states why ("very quiet (-52 dBFS)", "silence: muted or wrong device"), and
there is a live level meter. Below about -55 dBFS speech is near the room noise and will still be missed.

## 2. Voice

Playback is not the problem: audio arriving at the output matches the engine's own WAV (correlation 1.0, difference
57 dB down, no clipping; `bench/playback_check.py`). So the quality complaint is about the model or voice. Answers are
synthesized sentence by sentence, which may still affect rhythm; that was not isolated.

18 voices are in `samples/voice_blind/` with the same five answers, loudness matched. Current default is unchanged
(Pocket, marius) until you choose.

| Engine | Time to make 1 s of speech (CPU, 8 threads) | Licence | Voice provenance | Notes |
|---|---|---|---|---|
| Kitten TTS 2 Mini (int8) | 0.12-0.14 s | Apache-2.0 | model's own voice packs; speakers not documented | English path runs without espeak (GPL) |
| Kokoro 82M (fp32, int8) | 0.13-0.15 s | Apache-2.0 weights | model's voices | needs espeak/phonemizer (GPL) |
| Pocket TTS 100M | 0.19 s | CC-BY-4.0 weights | CC0 / CC-BY VCTK voices | current default; streams |
| Chatterbox Nano 110M | 0.46 s | MIT | built-in voice unverified; CC0 / CC-BY references | output watermarked |
| Chatterbox Turbo 350M | 1.15 s (slower than speech) | MIT | same | output watermarked |
| Qwen3-TTS 0.6B | 2.9 s | see REPORT.md | model's speakers | too slow on CPU |

Chatterbox takes about 4 s per two-sentence reply and the server does not stream within a sentence. Any engine can be
tried live: `--tts kitten-mini --voice Eleanor`, `--tts chatterbox-nano --voice builtin`.

**Kitten TTS 2 1.7B was not downloaded.** Its "Stellon Labs Community License" is not open source: commercial users
must register, it ends above USD 1M revenue or funding, and it requires "Powered by KittenML".

### Founder rating (blind, 2026-12-16)

| Rated natural / clear | Voice |
|---|---|
| 5 / 5 | Pocket george; Kokoro fp32 af_heart; Kitten mini Eleanor |
| 4 / 4 | Kokoro int8 af_heart; Kitten mini Grace |
| 3 / 5 | Qwen3 Aiden |
| 2 / 2-3 | Chatterbox Nano (CC0 reference, "too echoey"); Kokoro bf_emma |
| not scored | Kitten mini Danny (clear 4, "better than what we have"); nine skipped, including Pocket marius, the current default |

Skipped voices were not necessarily heard in full. **No final choice yet:** `demo/final3.sh` plays the three through the
runtime. The set was made with the Python Pocket engine, while the runtime uses the Rust binary, so confirm George there.

## 3. Speech recognition (synthetic voices only)

25 control sentences x 4 voices x clean / 10 dB noise / very quiet = 300 clips (`results/stt_compare_synth.json`).
"Material" means figures, periods, units, currency, negations and document names.

| Recognizer | Material correct | Word error rate | Median latency |
|---|---|---|---|
| Parakeet TDT 0.6B v2 int8 (CC-BY-4.0) | 296/300 | 6.3% | 71 ms |
| Whisper small.en | 292/300 | 6.8% | 0.62 s (1.16 s in this run, before a request fix) |
| Whisper large-v3-turbo | 298/300 | 5.6% | 5.7 s |

Turbo is too slow on CPU. Parakeet is the fastest, but writes some figures as words ("july twenty twenty five"), which
the engine's table step rejected. So Whisper small.en's text is sent and Parakeet is the second opinion.

**Svarah was not evaluated** (still 403; terms not accepted). **No real Indian-English speech has been measured.**

## 4. Confirmation

Before: any number, date or document word asked. Now it asks only if the two recognizers differ on a material item, the
recognizer is very unsure of one, the text contradicts itself, or a held sentence still sounded unfinished. It asks by
voice; "first", "second", "yes", "no" or simply asking again all work. The original transcript is kept in the log.

| Measure | Result | Target |
|---|---|---|
| 42 spoken questions through the daemon: asked | 2 (was 38) | |
| 300 control clips, small.en checked by Parakeet: unnecessary | 2.4% of correct transcripts | under 5% |
| Same: material errors sent without asking | 0 of 8 errors | 0 |

These are synthetic voices, and two recognizers can share an error. The 0.35 word-confidence threshold is an untuned
development value. The two questions asked: one heard "2024 to 2024" in both, one garbled a file name.

## 5. Conversation

Hands-free mode listens continuously with a state line (LISTENING / HEARING YOU) and instant mute (`m`). Smart Turn v3.2
(BSD-2, 13 ms) can hold a sentence that sounds unfinished for about 2 s. **It is weak here:** all 100 whole sentences
passed, but only 15 of 100 cut ones were held. In the live test, "total revenue for April to Sep-" was judged complete on
the last run and answered with April's figure. Do not rely on it.

The mic is ignored while a reply is generated or spoken. Talking over a reply (`--barge-in --aec webrtc`) is **not
tested with a person**, and there is no full-duplex claim. `x` interrupts.

## 6. Spoken rendering

Citation identifiers are removed even when the model writes them in malformed blocks; Markdown marks are dropped;
"financial year 2025-2026" and "INR 8,280 thousand" no longer withhold whole answers. Delta text is never spoken.

## Regression check: typed and spoken pass counts

Same 42 development questions: typed 16, spoken before 16, spoken now **12**. Of the four that changed, three are
follow-ups with the same transcript as typed; typed repeats of those three now fail twice too, so the engine varies
between runs. One is a real speech difference: Whisper dropped the leading "What" and the question was then not
answered. The second recognizer does not flag that, because no figure or name changed. A single run of 42 is too small
to show whether voice is better or worse than before.

## Resources

RAM: Parakeet 814 MB, Whisper 564 MB, Pocket 446 MB, runtime 44 MB (the turn model was not measured). No GPU use.
qwen3:14b: 50.3 tok/s alone, 49.0 with both recognizers running non-stop (3 runs each). Inference is local; downloads
were the only network use.

## Acceptance criteria

| Criterion | State |
|---|---|
| Reliable real microphone capture | defect fixed; **needs your test** |
| Natural voice approved by you | three rated 5/5; final pick **open** |
| Pronunciation of financial and technical terms | **open**: judge it in the listening set |
| Less confirmation | met on synthetic speech |
| Automatic turn detection | works; unfinished-sentence detection weak |
| Reliable interruption | keyboard: measured earlier; voice: **not tested** |
| Little interference with Qwen | met (-2.6% worst case) |
| Fully offline inference | met |
| Licences | listed above; GPL (Kokoro) and voice provenance questions remain |

The engine's accuracy is unchanged and still far below 95%. Retrieval and semantic-planning research are untouched.

**2026-12-16:** candidate A (Pocket TTS, George) selected provisionally by the founder. Live build mismatch and default change: see KIVON.md.
