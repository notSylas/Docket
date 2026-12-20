# Audio-path experiments, 2026-12-18 (simulated, file-based; NO microphone or loudspeaker used, founder's session untouched)
Reproduce: `voice-rd/tools/aec_sim_eval.sh` (echo/double-talk), `voice-rd/tools/partial_replay.py` (provisional text), `voice-rd/tools/soak.py` (gateway soak). New runtime subcommand: `docket-voice-rd aec-sim --far WAV --near WAV [--aec speex,webrtc --delay-ms N --echo-gain G --near-start S --out DIR]`.

## 1. Echo cancellation with the user talking over the assistant (simulation)
Assistant voice (Pocket George, 10.6 s) -> delayed 40-200 ms, 0.4-1.2x gain, two decaying reflections -> mixed with a recorded question that starts at 3 s. Frames processed exactly as the live front end does. The simulation is **linear and fixed-delay**; a real room, speaker distortion and moving delay are harder, so this is an upper bound, not a room test.
* The cancellers add one 10 ms frame of delay; the metric compensates for it (checked with a silent far end: 93% retention).
* Speex: 12.7-17.9 dB attenuation of the assistant while it talks alone; the user's words are kept (retention 0.86 amplitude).
* WebRTC: 28-62 dB attenuation but it **removes much of the user's speech during double talk** (retention 0.38) and visibly corrupts it.
Whisper small.en on the user's part (clean clip: "I have a meeting on the 3rd of March and I still have not finished the budget review. What should I do first?"):

| echo | no canceller | speex | webrtc |
|---|---|---|---|
| delay 40 ms, gain 0.8 | "$700 which is having a meeting on the third of March and I still have not finish…" | matches the clean clip | not run |
| delay 120 ms, gain 0.4 | "$200 which is I have a meeting on the 3rd of March…" | matches the clean clip | not run |
| delay 200 ms, gain 0.8 | "$200 which I have a meeting on the third of March…" | matches the clean clip | not run |
| delay 80 ms, gain 1.2 (echo louder than the user) | "…$750 higher than I still have not finished the cost rose by $300 o…" | matches the clean clip | not run |
| 40 ms, 0.4, "Give me two tips for planning my week" | matches the clean clip | matches | "Give me a few tips in my week." |
| 40 ms, 0.4, long question | matches the clean clip | matches | "…budget review of the board, but I do first." |
Meaning: without cancellation, the assistant's own words get transcribed into the user's turn (self-answering risk), speex removes that in every condition tried, and **WebRTC should not be used for barge-in** (it is not used by `alpha.sh --barge-in`, which selects speex). Not shown: a real loudspeaker in a real room; `--barge-in` remains experimental until you test it with a person.

## 2. Provisional transcripts (Parakeet window re-decode, recorded speech)
* 8 s window (old): a 15 s utterance lost 19 of 47 words from the start of the preview and re-worded the shown text on 7 of 17 updates.
* 16-20 s window (now 20 s): 0 words lost at 15 s (2 of 62 at 22 s), stable on 17/17 (15 s) and 21/27 (22 s); decode median 130-180 ms, max 340 ms, one decode at a time. Short clips: 3-6 updates, last preview equals the final text for the 5 s clip.
* Zipformer (installed streaming transducer) was measured earlier (REPORT.md section 3): real incremental text but WER 0.24, so it stays out of the path.
* Not exercised: live audio, CPU contention with a concurrent final decode, cancellation of a provisional decode mid-flight.

## 3. Speech engines through the real synthesis path (headless, scratch alpha, rule-routed question, 0 Qwen)
Pocket george, Kokoro af_heart and Kitten mini Eleanor each synthesized the same composed answer ("You have six documents: …") without error; first audio chunk cold: Pocket 168 ms, Kokoro 988 ms, Kitten 1060 ms (cold process start; earlier warm measurements are in REPORT.md). Kitten Danny uses the same engine and was not separately run. Subjective quality: not assessed.

## 4. Turn ownership, stale audio, bounded queue (unit tests in `audio.rs`)
Older-turn synthesis cannot add audio to a newer turn; a producer blocked on a full queue is released by a flush within 300 ms; the queue never exceeds 30 s; a flushed turn cannot resume. 32 runtime tests pass.

## 5. Device loss
Found: a vanished microphone stopped delivering audio without closing the stream, so the companion stayed "listening". Now after 2 s of silence on the capture channel it logs `audio_lost` (and `audio_restored` when audio returns) and the desktop shows "Microphone: ...". Playback-device loss and sample-rate change are not handled specially (cpal error counters only). Not tested by unplugging hardware.

## 6. Gateway soak (150 rounds: new conversation, inventory, calculator, spoken report, task start/cancel, delete, switch)
1.3 s, 0 failures, gateway 24 -> 25 MB, 4 open files and 1 thread before and after, 13 conversation files left. `kill -9` of the gateway leaves a stale socket; a restart rebinds it and restores the latest conversation. Worker-kill recovery was not run.
