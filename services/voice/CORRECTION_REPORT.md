# KIVON architecture correction (2026-12-18)

Nothing is committed. None of this has been tried by a person, and the model-backed behaviour is **not verified**: the replay
and audio tests use a stubbed language model and document engine.

## 1. Root causes, from the logs of your session (23 turns)

| What you saw | Cause |
|---|---|
| "What was our revenue in March?" answered with the notice period | "Okay, ..." was read as "yes" to the previous offer, which was sent in place of your question |
| "explain neural networks instead" ran a spreadsheet calculation | The offer word "net" matched inside "networks" |
| "Responsibilities of both parties" answered about "okay give brief overview" | The follow-up rewriter used your filler words as the topic |
| "Anything interesting?" and "which document next?" gave a menu and a file list | Both were routed to the suggestion template |
| Three-sentence history of AI; "keep it simple" only promised | One fixed chat instruction, at most three sentences |
| "1950s" answer not spoken | The speech check could not verify a decade |
| "Stop" and the wake name did nothing while it spoke | With talk-over off, the microphone was ignored during playback |

The common fault: conversational context was allowed to **replace** what you said.

**Payment terms:** the engine declined (no citations). The passage was in scope; a polluted earlier turn in the history is the
likely cause, but that cannot be confirmed without a model run.

## 2. Was RC02 launched correctly?

No. The voice was Pocket "george", not Supertonic F1. The evidence points to voice being started with `app/alpha.sh voice`
from a terminal, which dropped the voice settings that only `app/kivon-rc.sh` set. Speech recognition, private mode and gateway
code were correct. The chosen voice is now remembered with the scratch library, whichever command starts voice.

## 3. Architectural corrections

No new router or memory layer.

- **One rule at one place:** context may complete what you said, never replace it. A rewrite that loses your words is discarded.
- An offer is accepted only when the utterance is nothing but an answer to it.
- Earlier turns go to the document engine only when the question depends on them. Turns that found nothing are left out.
- Suggestions, observations and recommendations are three different requests.
- A model-based intent resolver was **not** built or evaluated; it needs a model allowance.

## 4. Before and after (replay of your session)

| You said | Before | After |
|---|---|---|
| "What are the responsibilities of both parties?" | "Who does okay give brief overview ... apply to?" | Sent as you said it |
| "What else should I be aware of before signing?" | A template about your filler words | Sent to the document, as you said it |
| "Okay, what was our revenue in March?" | "What is the notice period ...?" | Sent as you said it, with no earlier history |
| "Do you see anything interesting in these figures?" | Suggestion menu | "Revenue rose 21.7% from January to April (9,200 to 11,200). Costs rose 11.5% ... revenue grew faster than the recorded costs ..." |
| "Which document should I look at next and why?" | File list | Harbor Menu Prices, with the reason, and a statement that it has not been read yet |
| "timber." | A lecture on timber | Asks what you meant |
| "actually explain neural networks instead" | A revenue-minus-costs calculation | General conversation (see the assumption below) |

The last row assumes the model classifies that sentence as chat. It was never asked.

## 5. Interruption

While KIVON speaks (talk-over off, the default), it now listens for its name or "stop" only. Neither waits for the model or
document routing. Playback is flushed and the old request cancelled; after the name, your request is kept.

Tested with synthetic recordings in a simulated room with echo, no microphone or loudspeaker:

| Said during a reply | Result |
|---|---|
| "Stop." | Cut off within about half a second; nothing further |
| "Hey Kivon, what was our revenue in March?" | Cut off; the request was heard correctly |
| "Hey Kivon." pause, then the question | Cut off; the question was heard correctly |
| Unrelated remark | Not interrupted |
| Its own voice echoing | Not interrupted |

This does **not** show that it works in your room with your voice. Limits: "stop" is ignored for a reply in which KIVON has
itself said "stop" (the name still works); interrupting before speech begins was not tested. The desktop's "Stop speaking"
button is unchanged. `--voice-stop off` disables the listener.

## 6. Relevance

Checked on the request side: a rewritten request that drops your words is never sent. There is still **no check that an answer
is relevant to the question**, and no automatic retry after the engine declines.

## 7. Context and conversation quality

Reply length now follows the request: brief, detailed, simpler, more, or correction. A lone unrecognised word gets a question
back. Unanswered turns and unrelated "working on" topics no longer enter chat or document history. Same model, unchanged.
Whether the longer and simpler answers are actually good is unverified.

## 8. Proactive observations

Computed from figures already cited in the conversation: change over the period, revenue against recorded costs, dips and
largest moves; highest and lowest for non-time tables. "Revenue less recorded costs" is never called profit. It only sees
figures cited earlier in the same run, and finds nothing in prose documents.

## 9. Remaining limitations

- Model-backed behaviour is unverified: payment terms, chat length and quality, turn classification.
- Speech recognition: 21 of your 23 turns, synthesised and replayed as audio, matched the typed path. "Okay, and April" was
  heard as "OK in April"; the other difference was "Okay" written as "OK".
- "What else could we investigate?" still gives a fairly mechanical list.
- Existing backend test failures, unchanged: 7 missing `pint`, 1 module missing `hypothesis`, 1 citation-grant test, 1 table
  recovery test.

Tests: voice 183 (2 skipped), runtime 41, desktop 162, daemon 99, backend all other tests pass.

## 10. Resources

- **One Qwen generation was made, against your instruction** (271 tokens, 7 seconds, a bakery description). A leftover
  benchmark file of mine was named `concurrent.py`, so Python ran it as an import when I started another script. It has been
  renamed. It touched no documents.
- No other generations, no downloads, no external services.
- Your session used 15 document-engine and about 21 gateway model calls. The earlier RC02 work used about 108 of its 100.
- A shared counter now covers the gateway and document engine started by the launcher (`ALPHA_GEN_CAP`; `0` blocks all).
  Scripts run by hand are not counted, as the incident above shows.
