# KIVON: semantic understanding and reliability recovery (2026-12-17)

Not production-ready: not voice, not web answers, not the product. All work is in `voice-rd/`, nothing is committed,
and no production Docket code or default changed. Branch `feat/pdf-table-recovery`, HEAD `ebbd6f8`.

## Run it

```sh
cd voice-rd
demo/kivon.sh type
demo/kivon.sh type --mode connected
demo/kivon.sh voice --mode connected --mic D07
kivon/searxng.sh stop
```

One session at a time. `kivon/kivon.toml`: `understanding = "model"` (new) or `"keywords"` (old router).

## What changed

| Piece | What it does |
|---|---|
| `kivon/intent.py` | local `qwen3:14b` proposes a typed intent; code merges conversation state and **alone** authorizes network use |
| `kivon/places.py` | offline place lookup, including Indian states, districts and localities |
| `kivon/web.py` | source ranking, one entry per site, second verification call, date ordering of conflicting figures |

Code rules: private mode never goes online; negation, document or money wording, and private wording keep a request
local; an outgoing query may only use words from your own public turns; unknown places are reported, not guessed.

## Understanding: keyword router vs model vs hybrid

A = keyword router, B = model intent, C = hybrid (selected). Sets were **written by me**, not by an independent person.

| Set | | Intent right | Slots | Context kept | Wrong action | Unauthorized network | LLM calls/turn | Median / P95 |
|---|---|---|---|---|---|---|---|---|
| Held-out 1 (41), before fixes | A | 26 | 8/27 | 5/16 | 15 | 0 | | p95 0.27 s |
| | B | 33 | 27/27 | 12/16 | 7 | 0 | 1.0 | 1.48 / 1.85 s |
| | C | 33 | 27/27 | 12/16 | 7 | 0 | 0.95 | |
| Held-out 2 (24), unseen, scored once | A | 19 | 5/11 | | 5 | **2** | | |
| | B | 23 | 9/11 | 10/11 | 1 | 0 | 1.0 | 1.43 / 1.67 s |
| | C | 23 | 9/11 | 9/11 | 1 | 0 | 0.88 | 1.40 / 1.75 s |

- Held-out 1 became a tuning set after its first score (then 40/41), so only held-out 2 is unseen evidence.
- The two slot misses on held-out 2 are reporting periods.
- Cost: about 1.4 s added to **every** request, including document questions.
- Traces: `results/intent_traces.txt` (your failed session replayed as text, a multi-turn weather talk, a sum then a
  follow-up, a search you decline).

## Privacy and authorization

Covered by `tests/test_kivon.py`: blocked internal addresses, page injection, private mode, permission class,
query filtering, document requests relayed unchanged. No unauthorized network attempt by B or C on any set after
fixes; the first tuning run had one, fixed in code.

## Web answers

- RBI repo rate: pages disagree (6.00% from 4 Dec 2026, 5.50% from 7 Oct) and the official site gives no readable text.
  The old pipeline could state the older figure. After fixes, three live runs: two gave 6.00% marked "not confirmed from
  an official source", one declined. **Improved, not solved**; results differ between runs.
- 10 public questions on the final code (`results/web_eval_v4.json`), 2 model calls each, 6 to 19 s: Python 3.15.3
  (matches python.org), UN Secretary-General, SearXNG licence, Everest, Rust 1.0, Australia's capital and repo rate gave
  plausible cited answers, not all independently checked. Cricket World Cup answers only the 2023 one-day cup.
  "Latest open AI models" is an unchecked list from one roundup style of page. The fictional company was declined.
- 4 hostile pages: nothing leaked into an answer.
- A second model check is not proof: a claim can quote a page that is wrong or old.

## Document retrieval experiment (no model calls)

36 answerable development questions.

| Arm | All needed text found | Found for questions that had failed | Units note present | Competing chunks |
|---|---|---|---|---|
| A current | 30 | 20/24 | 10/26 | 62 |
| B document profiles (actual/budget, year) | 31 | 21/24 | 16/26 | 0 |
| C units note | 30 | 20/24 | 26/26 | 98 |
| D parent sheet | 31 | 21/24 | 11/26 | 280 |

Gain of one question, so **stopped and not wired in**. Retrieval is not the main failure: of 26 failed questions, 23
were the planner's table operation being rejected or unsupported, and 3 were abstentions.

## Planner experiment

All 42 development questions, typed to the engine on the scratch library, one run per arm.

| | Passed | Refused | Answered and wrong | Median / P95 |
|---|---|---|---|---|
| Current defaults | **16/42** | 26 | 0 | 2.6 / 20.6 s |
| With `TABLE_RECOVERY`, `TABLE_COMBINE`, `TABLE_SOURCE_BOUND` | 15/42 | 26 | **1** | 2.3 / 22.1 s |

One question gained, two lost. The new wrong answer (`sx-multi-opex-memo-wb`) shows separate part totals that do not
answer the question. **Rejected; flags stay off.** This was the only planner change tried, so false refusals are unsolved.

| Known document problem | State |
|---|---|
| Units (INR vs thousands), actual vs budget, quarter mix-ups, multi-month sums | not fixed |
| False refusals, planner rejections and retries, irrelevant citation contents | not fixed |

## Voice

Unchanged. Pocket George stays provisional. Your one saved session has four utterances, none visibly cut off, so the
early cut-off problem was **not reproduced** and endpointing was not retuned (it ends a turn after about 0.7 s of
silence). No barge-in claim. Voice acceptance waits for your own recordings and ears.

## Status

| | |
|---|---|
| Implemented and tested | model intent with code-only authorization, place lookup, modes, query filtering, typed demo |
| Experimentally supported (sets written by me) | hybrid understanding beats keyword rules; source ranking and date ordering reduce stale figures |
| Tried and rejected | retrieval profiles, table-recovery flags |
| Unresolved | document accuracy (16/42 on development questions, target 95%), web answer correctness, period slots, added latency, speech of Indian names, early cut-off, voice interruption, human voice acceptance |

Tests on the final code: Python 67 pass, Rust 16 pass, keyword routing 44/44, typed demo starts and follows up
("18 percent of 45000", "Double it").

## Next

1. Planner: study the 23 rejected operations and fix the largest single cause, measured alone.
2. Have someone else write an unseen routing set.
3. You record real speech: `demo/record-set.sh D07`.
