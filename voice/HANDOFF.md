# Handoff: KIVON assistant in `voice-rd/` (status at 2026-12-16)

> **Update 2026-12-17:** read [SEMANTIC_RECOVERY.md](SEMANTIC_RECOVERY.md) first. It replaces the open problems 1 and 4 and
> the test counts below: understanding is now model intent with code authorization (`kivon/intent.py`), tests are
> Python 67 and Rust 16, document accuracy is still 16/42, and the search container is stopped.

## Project and goal

Docket is a local-first document intelligence system. **Primary goal, unchanged: at least 95% strict evidence-grounded
accuracy.** `voice-rd/` adds an experimental assistant, "KIVON" (provisional name, not a cleared trademark; keep name and
wake phrase configurable), on top of the existing engine: voice, wake phrase, web search with citations, weather.
Voice and web must extend the engine, not replace it.

The founder's verdict on the first spoken session: "we need to work a lot, its completely shit". Treat voice as not working
well until a person confirms otherwise.

## Repository state

- Root: `/home/pc/Desktop/Rajdeep_Dev/Local_Agent`. Branch `feat/pdf-table-recovery`, HEAD `ebbd6f8`.
- **All of `voice-rd/` is untracked. Nothing from the voice work is committed.** A `git clean` would destroy it.
- Pre-existing changes that are not part of this work; leave them alone: `evals/dqc2/oracle_controls.py`, `#/`,
  `docs/research/upgrade/23-51*.md`, two untracked `.jsonl` files under `evals/`.
- Mainline for product work is `rust-app` (see project history); this voice work is isolated R&D.

## Rules that must be kept

- No push, merge or destructive Git operations. Commit only if the founder asks, with no AI co-author line.
- Never touch real user data: `~/.local/share/docket` is the founder's real library. Use the scratch library only
  (`demo/scratch-env.sh`).
- Keep work inside `voice-rd/` where possible. Do not change production Docket code or defaults.
- Do not access sealed qualification questions.
- No paid services, no mandatory proprietary inference APIs, no desktop control or screen recording.
- Never send documents, history, audio or credentials to a search provider. A model's guess must never be able to
  choose a network route.
- Do not commit models, credentials or recordings. HF credentials are in `voice-rd/.hf-cache/`; never print them.
- The founder approves the voice. Selected (provisionally): Pocket TTS, George.
- Docs go in repository `.md` files. Verify licences before downloading anything.

## Run and test

```sh
cd voice-rd
demo/kivon.sh type                                    # typed, private mode (no network)
demo/kivon.sh voice --mode connected --mic D07        # hands-free; say "Hey Kivon"
demo/kivon.sh voice --mode hybrid --mic D07
kivon/searxng.sh start|stop                           # pinned SearXNG container, 127.0.0.1:8888

.venv/bin/python -I -m unittest discover -s tests     # 57 pass
cd runtime && . ./env.sh && cargo test --release      # 16 pass
.venv-kivon/bin/python bench/routing_eval.py          # 44/44
```

Run only one demo session at a time (a second one takes over the socket). Use `python -I` for scripts in `bench/`:
`bench/concurrent.py` shadows the standard module. The user's shell is zsh: do not give commands with trailing `#` comments.

## Architecture

```
mic -> Rust runtime (VAD, turn model, wake phrase, whisper small.en + Parakeet check) 
    -> kivon/gateway.py (speaks docketd's API over a Unix socket; typed client kivon/cli.py uses it too)
         documents  -> docketd, relayed unchanged (web/chat turns removed from history)
         inventory, calculator, chat (qwen3:14b), weather (MET Norway), web (SearXNG), hybrid
    -> Pocket TTS (Python 4.0.1, english_2026-10, voice george)
```

| File | Holds |
|---|---|
| `kivon/router.py` | keyword/regex routing, model tie-break between chat and documents only |
| `kivon/places.py` | offline place resolution (GeoNames world cities + Indian localities and states) |
| `kivon/tools.py` | weather (now and tomorrow), calculator |
| `kivon/web.py`, `net.py`, `privacy.py` | search, SSRF-safe fetch, quote-checked claims, outgoing-query rules |
| `kivon/gateway.py` | modes, permission for hybrid, cancellation |
| `kivon/kivon.toml` | identity, wake names, voice, mode |
| `runtime/src/main.rs`, `pipeline.rs`, `wake.rs`, `speech_plan.rs` | conversation loop, standby, what is spoken |

Reports: `KIVON.md` (this milestone), `VOICE_QUALITY.md`, `INTEGRATION.md`, `REUSE_AUDIT.md`, `REPORT.md`.

## What works, and how it was verified

- Standby, wake, question, follow-up, sleep: verified with **synthetic speech** through a virtual microphone.
- George voice: live build now matches the build the founder rated (objective proxies only; not re-judged by ear).
- Wake phrase (Parakeet transcript match): synthetic speech 0/12 missed clean, 3/12 at 10 dB, 6/12 at 5 dB; no false
  wake-ups in the clips tested. Sherpa-ONNX keyword spotting was tried and rejected (missed half or more).
- Privacy modes, outgoing-query log (`data/kivon/outbound.jsonl`), SSRF blocking, 4 prompt-injection pages: tested.
- All 42 earlier document questions route to the document engine when history is given (41/42 without).

## Founder's live session and the fixes

Failures: state name not understood; "to" matched a town in Burkina Faso; "rain tomorrow" went to documents; search
service failed to restart; wake phrase repeated while awake asked "which did you mean"; chat invented an explanation.
**All fixed and replayed as text against live services. Not re-tested by voice.**

## Open problems, in priority order

1. **Understanding is brittle.** Routing and slots are keyword rules that break on natural, multi-turn speech.
   Proposed (founder asked "should I go ahead", not yet answered): have the local model extract intent and slots
   (for example weather / Miapur / tomorrow) from the recent conversation, with code still deciding what may go online.
   Test with messy multi-turn phrasing and real transcripts.
2. **No voice interruption.** The mic is ignored while the assistant speaks; barge-in is experimental and unvalidated
   on real hardware. Key `x` stops speech.
3. **Speech recognition of Indian names is weak** ("Telangana" heard as "Talanhala"/"Talangana"). No real recordings
   measured yet: `demo/record-set.sh D07`, then `.venv/bin/python -I bench/compare_stt.py recordings`.
4. **Web answers can be wrong.** A claim only has to quote a page. The RBI repo-rate answer gave two inconsistent rates.
   Source ranking is weak.
5. **Document accuracy is 16/42 spoken and typed** on development questions, far from 95%. Not rerun through the gateway.
   Untouched this milestone: INR thousands vs units, actual vs budget, reporting periods, multi-month sums, planner
   retries, false refusals, irrelevant citation contents.
6. Spoken replies are still long and literal (notes, "sources are on your screen", figures spelled out).
7. Before distribution: MET Norway needs a contact in the User-Agent; George is a real VCTK speaker (CC BY 4.0, attribute);
   delete the unused `models/kws`.

## Machine notes

Ubuntu, 30 GB RAM, Ollama with `qwen3:14b` (locked choice), Docker works without sudo, mic "Audiocular D07".
Venvs: `.venv`, `.venv-pocket`, `.venv-kivon`, `.venv-kitten` (turn model), `.venv-qwen`, `.venv-cbox`.
At handoff the `kivon-searxng` container is running; no demo processes are.
