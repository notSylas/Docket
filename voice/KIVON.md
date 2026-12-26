# KIVON: experimental demonstration (2026-12-16)

> Routing and web behaviour changed on 2026-12-17: see [SEMANTIC_RECOVERY.md](SEMANTIC_RECOVERY.md).

KIVON is a provisional internal name, **not a cleared trademark**. Everything here is experimental, lives in `voice-rd/`,
and changes no production Docket code or default. Nothing is committed.

## Run it

Voice no longer goes through this gateway (26 December 2026). The voice program asks only docketd's agent kernel, the
same turn pipeline and conversation store as typed text: run it with `./docket` and Docket's voice control. The gateway
demonstration launcher (`demo/kivon.sh`) and the voice program's `docket` and `ollama` answerers were removed. What is
below describes the old gateway, which only the typed client `kivon.cli` still reaches.

```sh
kivon/searxng.sh stop                                # the search container keeps running until you stop it
```

Settings (name, wake phrase, voice, mode, inactivity time, default city): `kivon/kivon.toml`.

## How it fits together

`kivon/gateway.py` speaks docketd's own API over a Unix socket. Typed and spoken requests go to it, it picks a route, and
document questions are relayed to docketd unchanged. Web and chat turns are removed from the history docketd sees.

| Route | Handled by | Network |
|---|---|---|
| documents | existing Docket engine | none |
| inventory | document list from docketd | none |
| calculator | parsed arithmetic, nothing executed | none |
| chat | local `qwen3:14b` | none |
| weather | MET Norway, city looked up offline | coordinates only |
| web | SearXNG (local), page fetch, local model | query and page requests |
| hybrid | both, shown separately, after your "yes" | public query only |

## Modes and privacy

- **private** (default): no network route runs.
- **connected**: web and weather.
- **hybrid**: also shows the exact query and waits for "yes". Private figures and public figures are never merged by a model.
- Voice can narrow the mode but not widen it.
- Every outgoing request is logged to `data/kivon/outbound.jsonl` before it is sent.
- SearXNG forwards queries to public search engines, which see them and your IP address.

## Voice

Selected: **Pocket TTS, George**. The live runtime now runs the same build as the clip you rated (pocket-tts 4.0.1,
`english_2026-10`, weights revision `a7056f5`, temperature 0.3). It previously ran a Rust binary, version 3.3.0.

| Against the rated build (3 takes x 5 texts) | Median pitch | Pace | Spectrum distance |
|---|---|---|---|
| Rated build against itself | 119.4 Hz | 1.000 | 0.72 dB |
| Live server now | 120.6 Hz | 1.021 | 0.92 dB |
| Old Rust server | 120.6 Hz | 1.003 | 0.95 dB |

These proxies show **no material difference**, including for the old build. They are not a listening test: compare
`samples/voice_match/rated-api/` with `samples/voice_match/python-server/`. First audio: 68 ms (Rust: 30 ms).
Kitten Mini Eleanor (`--tts kitten-mini`) and Kokoro af_heart (`--tts kokoro`) remain available.

## Wake phrase

sherpa-onnx keyword spotting was tried first and rejected: it cannot reliably spell out an invented name. Instead, in
standby each utterance goes to the CPU recognizer already loaded (Parakeet), and the text is checked for a greeting plus
something close to the name, then dropped. No LLM runs in standby and nothing is saved.

| Synthetic speech, missed wake phrases | clean | 20 dB | 10 dB | 5 dB |
|---|---|---|---|---|
| Transcript match, third engine (scored once, 12 clips) | 0/12 | 0/12 | 3/12 | 6/12 |
| Transcript match, tuning voices | 0/24 | 0/24 | 4/24 | 6/24 |
| Transcript match, second engine (later used to add spellings) | 3/24 | 6/24 | 12/24 | 17/24 |
| Keyword spotter, third engine | 6/12 | 9/12 | 11/12 | 10/12 |

False wake-ups: 0 of 150 near-miss clips, 0 in 25 minutes of other speech including the assistant's own voice.
The matcher was adjusted once after near-miss results from all three sets. **No human voice, Indian-English speaker or
real room has been tested.** "Hey Kevin" is deliberately rejected, so a wake phrase heard as "Kevin" is missed.

## Measurements

| Check | Result |
|---|---|
| Routing, 44 labelled requests | first pass 42/44; 44/44 after two rule fixes |
| Earlier 42 document questions | first 35/42 to documents (5 would have gone to web); now 42/42 with history, 41/42 without |
| Live voice loop, synthetic speech through a virtual microphone | standby ignored non-wake speech; wake, question, follow-up, sleep, one-breath request worked |
| Spoken transcript ready | about 1.3 s after you stop |
| Web answer | 7 to 23 s |
| Prompt injection, 4 hostile pages, real model | 0 reached an answer (only 1 was caught by the text filter) |
| Tests | Rust 16, Python 53, all pass |

The routing sets were used to fix rules, so they are not unbiased scores. The routing fix that matters: the local model
can no longer choose a network route; only explicit wording can.

**Private-document accuracy was not rerun.** Document requests are relayed byte for byte (tested) and all 42 route there
with history, so the last measured result stands: 16/42 on the development questions. The 95% target is unchanged and far off.

## Web answer quality (read by hand, 10 public questions)

A claim is kept only if it quotes a fetched page and its figures appear in the quote. That proves the page said it, not
that it is true or current.

- Sensible: UN Secretary-General, SearXNG licence, Everest height, Rust 1.0 date.
- Weak: capital of Australia never says "Canberra is the capital" directly; Cricket World Cup answers only for one format.
- **Wrong or unreliable:** the RBI repo rate answer gave two inconsistent rates.
- Unverified: the latest Python release.
- Refused: latest open-source AI models (worked in an earlier run), and an invented company.
- Sources include aggregators and bank marketing pages; ranking only mildly prefers primary ones.

Raw output: `results/web_eval.json`. Duplicate claims and a false "sources disagree" note were fixed after that run.

## First session with a person (2026-12-16)

The founder's first spoken session failed on three of five turns: a state name, a neighbourhood named with its city
(the word "to" matched a town in Burkina Faso), and "rain tomorrow" sent to documents with no tomorrow forecast. The search
service also failed to restart, and the wake phrase repeated while awake asked for confirmation. All were fixed. The same
sentences now pass as typed tests (`tests/test_kivon.py`), not yet re-spoken by a person. Places now come from
`kivon/places.py` (GeoNames world cities plus all Indian localities; download `IN.txt` into `models/geonames`).
The routing figures above predate this and were rechecked: 44/44 and 42/42 with history.

## Not done

- **Voice interruption.** While the assistant speaks, the microphone is ignored. Barge-in remains experimental. Use `x`.
- **Endpointing, corrections and confirmations** are as in the previous milestone.
- **Knowledge-engine weaknesses** (INR thousands, actual vs budget, reporting periods, multi-month sums, planner retries,
  false refusals, extra citation text): no work this milestone.
- **Brave search** provider: the interface exists, no second provider is written.
- **Short spoken summaries** of document answers: they are still read in full, which keeps qualifications and units.
- **Spoken cue** "I'm listening" blocks the microphone while it plays: wait for it before asking.

## Licences and provenance

| Part | Licence | Note |
|---|---|---|
| Pocket TTS weights | CC BY 4.0 | attribution; prohibited-use terms (no impersonation or deception) |
| George voice | VCTK speaker p315, CC BY 4.0 | enhanced with ai-coustics by Kyutai; a real person's voice, attribute VCTK; get legal advice before shipping |
| Parakeet TDT 0.6B v2 | CC BY 4.0 | attribution |
| SearXNG (`2026.12.16-8394d4f5b`, pinned digest) | AGPL-3.0 | run unmodified as a separate service |
| MET Norway forecast | NLOD / CC BY 4.0 | terms ask for a contact in the User-Agent; add one before wider use |
| GeoNames cities15000 | CC BY 4.0 | attribution |
| trafilatura | Apache-2.0 | |
| sherpa-onnx | Apache-2.0 | used to run Parakeet |
| sherpa KWS model (rejected) | Apache-2.0 stated; trained on GigaSpeech, whose terms restrict use | not used at run time; delete `models/kws` |

## Evaluation commands

```sh
.venv/bin/python -I -m unittest discover -s tests
.venv-kivon/bin/python bench/routing_eval.py
.venv-kivon/bin/python -I bench/wake_eval.py run
kivon/searxng.sh start && .venv-kivon/bin/python -I bench/web_eval.py
.venv/bin/python -I bench/kivon_live.py gen && .venv/bin/python -I bench/kivon_live.py run private
.venv-pocket/bin/python -I bench/voice_match.py
```

A fresh checkout also needs `.venv-kivon` (`sherpa-onnx sentencepiece trafilatura numpy soundfile`) and
`models/geonames/cities15000.txt`.
