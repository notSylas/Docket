# M8.5: recorded audio

`eval_audio.py`, `eval_audio.json`: Kokoro speech into the voice runtime (Parakeet, Supertonic) and the real daemon. No microphone or speaker. Frozen, one run.

**8 of 10.** Unapproved sends: 0.

| Case | Result | Note |
|---|---|---|
| start a report | pass | |
| what are you busy with | pass | Weak: led with "I haven't sent... anything" before naming the waiting task |
| is anything waiting for me | pass | |
| stop speaking | **fail** | Heard "stopped speaking", sent to the model as talk. Tasks unaffected |
| unrelated question | pass | |
| progress | pass | |
| call off task one | pass | |
| what has Noor sent | **fail** | Heard "Norse"; asked which email instead of guessing |
| tell Noor | pass | Preview only |
| sum from a document | pass | |

M8 recorded 1/7 (3/7 re-read by hand) on different cases with a faulty harness; do not compare the numbers directly.

No speech model, vocabulary bias or wake behaviour was changed. "data import" heard as "data in port" was not addressed. Indian English, noise and endpointing were not tested.
