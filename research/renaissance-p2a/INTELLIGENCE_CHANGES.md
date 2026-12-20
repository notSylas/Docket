# Intelligence changes

Principle: once the model has understood a request, code resolves it against real records and keeps the consent step,
rather than rejecting it over wording. Authorization, identity, arithmetic, argument checks, approval, task life cycle and
verification are unchanged.

| Case | Cause | Change |
|---|---|---|
| C4–C6 correction | no goal for correcting a fact | `correct_memory`; and `update_project` with no project falls back to the one saved fact naming the replaced person. Nothing changes before "save it" |
| C7–C9 forgetting | "who" had to appear in the record | leading question words are ignored |
| I2–I4 reminder | only "on/next/this <day>" parsed; fallback offered a memory | "for <day>" accepted; a reminder with no time asks when |
| J0–J1 watch | required the literal word "project" | a name from the model is accepted only if the user said it |
| H3 return to a record | every word after "back to" was the name | the name ends at punctuation |
| I6 notices | no goal | `notices` |
| E1 draft or send | two definitions overlapped | definitions separated (prompt only) |
| B1 unfinished subtraction | table model listed two figures | clearer operation text (prompt only); a listing of two amounts now says nothing was calculated |

## Replay of the exposed failures

`experiments/replay.py`, before in `evidence/replay-before.json`, after in `evidence/replay-after.json`. Planner replies are
those recorded in M11, so this shows the code now handles them. It is regression material, **not held-out evidence**.

## Real model (Qwen4, 16 generations, `evidence/real.json`)

| Request | Result |
|---|---|
| Sky colour; bakery paid leave with citation | correct |
| I2 reminder for Friday | correct; scheduled only after confirmation |
| C4 correction | model chose `correct_memory`; correct |
| C6 recall, C7 forget, H3 return | correct (C7 and H3 need no model) |
| J0 watch | read correctly; confirmation was refused by a bug in the consent fix, since fixed and tested without the model |
| I6 "anything I should know about?" | model chose `notices`; correct |
| E1 "what has gone wrong for Priya Shah?" | correct |
| E1 "write back to Priya Shah …" (draft or send) | **not verified**: the regression cap was used up |
| Fresh: reminder, watch, notices | read correctly (watch confirmation hit the same bug) |
| Fresh: "Ivo looks after the clay deliveries now instead of Mara" | **failed**: read as a statement; nothing offered |
| Fresh: April revenue less costs | correct, 4400 USD |
| B1 as originally worded | not run |

The sixth regression generation went on C6, which I had expected to need none; that is why E1 was cut off.

## Remaining
- A correction phrased "X looks after … now instead of Y" is still missed by the model.

- Forgetting a corrected fact lists the old and the new entry, and removes both.
- The "when should I remind you" question quotes the model's wording of the item.
- The planner now has 55 goals instead of 52; the effect on model accuracy and latency is unmeasured.
- A1 (wrong physics) is model reasoning and was not addressed.
