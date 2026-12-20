# M8.5: interruption

Simulated room, synthetic speech, stub kernel (`voice-rd/tools/interrupt_eval.py`). No microphone or speaker was used. Raw rows: `interruption_raw.json`.

**Result: latency was not improved. The runtime is unchanged.**

Unchanged runtime, "stop" cases repeated twice at three echo levels (30 runs that should interrupt): 30 detected, 0 false, 0 resumed old speech. From the end of the word to playback stopped: median 138 ms, 20 of 30 within 200 ms, 90th percentile 263 ms, maximum 775 ms. A full 14-case baseline: 30 of 30 detected, 0 false.

Tried: an extra transcription as soon as a short sound ends, on top of the 0.4 s cadence. Same repeated set: median 125 ms, 17 of 30 within 200 ms, 90th percentile 700 ms, maximum 1242 ms. Rejected and removed.

Model release after cancel, through the shared provider: the llama.cpp slot was idle 0.51 to 0.53 s after the caller hung up, and the next request answered in 0.12 s (`release.json`, three trials).

Not measured separately: word end to detection, and detection to playback stop. M8 recorded at most 8.2 ms for the second.
