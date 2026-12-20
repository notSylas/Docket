# Docket Live: shared-intelligence integration (R&D, 2026-12-16)

Voice and typed questions go through the same `docketd` `/v1/ask` request. The voice runtime adds no reasoning of its
own. It is **not production ready**: see Limitations. All questions and data here are public synthetic development
material in a scratch library; no sealed qualification question was read.

## Launch

    cd voice-rd
    demo/run.sh                      # push-to-talk on the scratch library (builds it on first run)
    demo/run.sh --source finance     # scope chosen at launch; speech can never change it
    demo/run.sh --os-echo-cancel --hands-free     # experimental

Enter starts and stops talking (and interrupts), `x` interrupts, `t <text>` types a question, `w <wav>` sends a
recording exactly as if spoken, `q` quits. For a risky transcript: Enter sends, `o` sends as heard, `e <text>` corrects,
`r` re-records, `x` discards.

## What happens to a question

| Step | Behaviour |
|---|---|
| Transcript | Whisper small.en; only safe corrections (e.g. "lack" to "lakh"); the original is kept |
| Risk check | Numbers, currency terms, dates, units, document names, negations: shown and held for confirmation |
| Request | Same builder for voice and typed; history via `AskRequest.history`; scope only from launch options |
| Progress | Short spoken notes from real `phase` events; unvalidated `delta` text is counted and dropped |
| Answer | Only the validated result, normalized deterministically; no LLM rewording |
| Speech safety | If any sentence cannot be spoken without changing a figure, the whole answer stays on screen |

## Examples (real daemon)

* Typed: "What was the actual Marigold Chai revenue in July 2025?" Screen: `... was 4725. [Revenue-FY2025-26.xlsx
  #chk_68767ce6]` with the excerpt. Spoken: "... was four thousand seven hundred twenty-five. The sources are on your
  screen."
* Spoken (recording): "What is the capital of Karnataka?" Abstained: "I don't know based on the available evidence."
* Spoken, `--source finance`: the board-memo target question (memo is outside that folder) was held for confirmation,
  sent, and abstained. The scope held.

Speech does not read out the units of a bare table figure ("4725"): it says what the engine wrote.

## Typed vs spoken parity

42 development questions from `evals/suites/gold-extended.yaml`, whole scratch library, same daemon
(`demo/run-parity.sh`; rows in `results/docket_parity.json`). Spoken input is **synthetic speech** (four Pocket voices),
not a human speaker. Follow-up cases were rerun with their gold history after a harness bug dropped it.

| | Typed | Spoken |
|---|---|---|
| Passes the gold patterns | 16/42 | 16/42 |

Same pass/fail outcome 40/42, same abstain flag 40/42, same cited files 40/42. No request errors.

**Errors from the existing engine (not voice).** 26 typed questions failed: 23 ended in "the table calculation could
not be completed" and 3 abstained. All 26 were refusals, not wrong figures. That is still far below the
95% target.

**Errors from speech recognition.** 5 transcripts changed something material by the figure/negation check (mostly
"FY" read and heard as "financial year", one "2024-2025" heard as "2024-2024"). One case failed only when spoken: the
file name came through as "revenue financial year 202526.xlsx" and the table path refused.

**Errors from normalization and synthesis.** Two normalizer gaps withheld good answers and are fixed with tests:
"financial year 2025-2026" and "INR 8,280 thousand". In the run above, two follow-up answers were still withheld (one of
them by the second gap, fixed afterwards and not rerun; the other has a malformed citation inside the text). ASR checks
of the answer audio flagged 4 files; a larger model confirmed the one numeric case as an ASR error. In
`sx-fu-memo-same` (first run) two ASR models disagree at one spot, a probable synthesis glitch. **No human has listened
to these files.**

**Confirmation burden.** 38 of 42 spoken questions were flagged as risky (date/period 36, number 29, document name 12,
unit 6). Parity ran with confirmation off. In real use almost every finance question would need a keypress; "explain
what a GST invoice is" is also flagged (false positive on a document word). The policy needs narrowing.

## Latency (real devices, gain 0, qwen3:14b warm)

20 turns through Docket, 4 recorded questions, every 4th interrupted; 15 measured. Milliseconds from end of speech.

| Stage | Median | P95 |
|---|---|---|
| Endpoint detected | 736 | 768 |
| Transcript | 1408 | 1459 |
| First audible sound (**progress note, not the answer**) | 2021 | 2146 |
| Validated result | 12203 | 14367 |
| First synthesized answer audio chunk | 12389 | 14575 |

The answer is heard after about 12 s for these document and table questions; nearly all of it is the engine. Playback
xruns 0, starvations 0, device output latency 37 ms. VRAM 14.9 GB (generation and embedding models both loaded).

## Cancellation (real daemon and worker)

3 repeats at each of 6 stages (`results/docket_cancel.json`), 18/18 reached the stage; no late events, no audio left
queued, no error or busy retry on the next question.

| Interrupted during | Runtime stopped | Daemon idle | Worker process gone |
|---|---|---|---|
| Speech recognition | 0.1 ms | 0.5 ms | not started |
| Retrieval | 0.1 ms | 46 ms | 4 ms |
| Model inference | 0.1 ms | 28 ms | 4 ms |
| Table computation | 0.1 ms | 25 ms | 4 ms |
| Synthesis | 0.1 ms | 0.5 ms | already finished its work |
| Playback | 0.4 ms | 0.9 ms | already finished its work |

Barge-in during playback (latency run, n=5): silence in 43 ms median, 45 ms max. Ollama's log shows generation tasks
cancelled when the worker is killed. The next question took about 12-13 s after a worker kill and 9-11 s otherwise.
GPU busy percentage was not usable: it read 100% with no process using the GPU.

## Real-device audio and echo cancellation

* `--os-echo-cancel` loads PipeWire/PulseAudio `module-echo-cancel` (WebRTC). Verified with live stream lists: capture
  and playback go through it; the module is gone after a normal exit and after `kill -9`; default devices unchanged.
  A first version bypassed it (audio stayed on the hardware devices); fixed by selecting the `pulse` device.
* **Echo suppression itself is not validated.** With this headset and webcam the microphones picked up almost none of
  the playback, and no person has talked over the replies. No full-duplex claim. Push-to-talk and `x` are the
  supported way to interrupt.

## Extended session

20.1 minutes, 44 turns through Docket with every 5th interrupted (`results/docket_stability.json`): 0 errors, 0 missed
endpoints, 0 xruns, 0 starvations, 0 stale events. Median first audible sound was 1.94 s in both halves; no slowdown.
Runtime memory 45 to 53 MB (peak 57). Whisper (590 to 771 MB) and Pocket TTS (467 to 779 MB) grew from start to end;
Pocket ended near its level in the earlier 30-turn run, but 20 minutes is too short to rule out a slow leak.

## Models

Pocket TTS (official Rust binary) stays the provisional primary. `kyutai/pocket-tts` and `ai4bharat/Svarah` still refuse
access (403): the terms must be accepted on each Hugging Face page. No human listening ratings exist; the blind set
in `samples/blind/` is untouched.

## Limitations

* No human speech was used in any test; accented, noisy or far-field recognition is unmeasured.
* Accuracy is the engine's, and is far below the 95% objective on this set.
* Confirmation triggers too often to be comfortable.
* The demo was driven by scripts, not by a person at the keyboard and microphone.
* Markdown tables in answers are not read aloud.
* Licensing questions from Phase 0 (including GPL phonemizer exposure) stay open: see `REPORT.md`.

## Recommendation

Keep the integration shape: a thin voice client of `docketd`, speaking only validated results. Do not ship it yet.
In order: (1) have a person run the demo with their own voice and speakers; (2) narrow the confirmation rule;
(3) let the accuracy work reduce table refusals, which voice inherits unchanged; (4) rate the blind samples and accept
the gated terms before choosing models.
