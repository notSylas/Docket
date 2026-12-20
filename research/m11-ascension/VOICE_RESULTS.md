# Voice results

Synthetic speech in a simulated room. **No microphone or speaker was opened and no person has tried this build.**

## Interruption (`voice-rd/tools/interrupt_eval.py`, 14 cases x 3 echo levels; `logs/interruption.json`)

- Intended interruptions detected: 29/30. Missed: "Stop" over a long spoken preview at the loudest echo (0.8).
- False interruptions: 0 in 42 runs.
- Short "stop" or name cases (14 detected): playback stopped a median of about 57 ms after the word ended, worst 295 ms;
  negative values mean it stopped before the word had finished.
- Detection to silence, where logged: under 9 ms.
- Model cancellation: sent in all 6 "while thinking" runs. The kernel was a stub.
- With talk-over off (the default), a question without the wake name spoken over a reply is ignored (3/3): it is lost and
  has to be repeated.
- Not measured: resource release, time until ready again.

## Spoken requests through real recognition and the real service (`audio.py`, no model)

15/15: 12 memory and reminder phrases, "data import" twice, "stop speaking" (heard as "stopped speaking", handled).
"That's outdated, update it" was heard as "…updated"; it is now accepted. The first version of the check had passed it while
nothing was done; the check was tightened.

The recogniser was Parakeet. The earlier "data in port" error came from the small.en fallback, which is now behind it.

## Controls

Microphone and speaker choice in the desktop's voice menu; `app/docket.sh audio` lists devices. Input and output level stay
in the system's sound settings; Docket does not change them.
