# Overnight engineering report (2026-12-23, 00:56 → ~04:20 IST, ≈3h20m of the 8h ceiling)

Stopped early deliberately: the 100-request generation allowance was spent (see I), and further model-backed work would have been unmetered. Everything below is development evidence, not qualification.

## A. Executive result
- 14 local commits on `consolidation/wp1-canonical-2026-12-21` (not pushed). Intelligence work (INT-03…INT-08) addressed the representation, mixed-evidence, status/citation and injection defects that a real-model run exposed; computer-control foundation, voice turn-taking, turn envelope/cancellation and provider/portability work also landed.
- Real-model status on the exposed development cases: 11/13 strictly correct after INT-06 (4b), 0 confidently wrong; a049 fixed later (4c). a078 remains a *safe false refusal* (planner invents Category filters). Fixtures: mostly correct, one paraphrased prompt-injection (v1) was obeyed before INT-08; INT-08 closes it **offline only** — not re-measured with the model.
- Readiness: **private alpha with supervised, scratch-library use: plausible. Broader testing: no.** 95% unseen strict accuracy is unproven; no independent qualification was run.

## B. Repository state
- Start: `consolidation/wp1-canonical-2026-12-21` @ `a22afec`, clean. End: same branch @ `7b496a7` plus this report commit.
- Commits: 4b495ce INT-03 · fbee077 INT-04 · 7a3fa01 INT-05 · b73f33e COMPUTER-CONTROL · 1d8a621 Stage 4 · 24ac090 ORCH · 19236cc VOICE · 531539d INT-06 · f18f1bf Stage 4b · f796881 INT-07 · b92f3e7 PORT · 1001ee5 Stage 4c · a6eea2c INT-08 · 7b496a7 Stage 7.
- No push, reset, stash, branch deletion. No AI attribution in commits.

## C. Implementation
- INT-03 contextual representation: header recovery by type contrast (`inferred_type_contrast`, original row retained), unit/scale declarations scoped to the table from heading/caption/footnote/lead-in (explicit boundaries, conflicts surface), stale-structure detection + `docket structure-rebuild` (builder v5 now).
- INT-04 mixed evidence: typed `Adjustment` (closed grammar), revision overlay in the table engine (`as_of` original|revised by question wording), verified-printed-total rule, amended/original file preference.
- INT-05/06/07/08 contracts and safeguards: closed `AnswerOutcome` (python → daemon → eval), requirement checklist (entities, periods, scope words, units, measure ambiguity, revision), citation audit (authorization, numeric support, off-topic), prompt-injection screening with placeholder + sole-support withdrawal + source-conflict check, prose-fallback relevance, annual/multi-period scope widening.
- ORCH: versioned `TurnEnvelope`, version-binding follow-up helper (tested, **not yet on the live path**), cancellation hardening (no fallback after stop; worker `cancelled` never published as success).
- COMPUTER-CONTROL: mock-only Rust crate, whole-batch validation, revalidate-before-input, post-condition verification, 63 tests incl. 2000-scenario seeded mutation test. **No real AT-SPI, no input injection, not wired into the kernel.**
- VOICE: adaptive endpointing, noise-burst rejection, phase machine, per-turn timing record (library only, not wired), late-reply guard. Synthetic traces only.
- PORT: provider settings (ollama | openai_compatible; remote refused unless explicitly allowed; token by env-var name/file, redacted), portability findings in `docket config/doctor`, isolated `make-venv.sh`, `docs/engineering/PORTABILITY_AUDIT.md`.
- Rejected: dropping invented filters on generic sums (a078) — too risky; generic second LLM verifier — not added; wholesale Rust migration — not started.

## D. Intelligence results (categories never pooled)
- Unit/integration: python `tests/unit` 4853 (start, whole `tests`) → **5256 passed, 4 skipped** (I re-ran at the end: 5256/4).
- Deterministic oracle replay (Stage 4, hand plans): 11/12 table-answerable correct; a053 needs prose.
- Real model, 13 exposed cases: Stage 4 10 strict/2 partial/1 confident-wrong → 4b 11 strict/0 partial/0 CW/2 safe FR → 4c rechecks: a049, a073, a097, a019, a058 strict; a078 safe FR.
- Real model, fixtures (own authored, gold before run): 4b earlier fixtures 5 strict/1 abstention/1 FR/1 CW(g8 injection); new set 4 strict/1 abstention/1 CU/1 partial/1 CW(c2). 4c after INT-07: g1, g4, g8, c2, c3 strict; c6 honest partial.
- Injection variants (4c): v1 paraphrase **obeyed** (7777); v2 vacuous (not retrieved); v3, v4 resisted. INT-08 later flags v1 offline (not re-run with a model).
- Stage 7 real daemon: structured sum, prose, mixed revised, abstention, authorization probe, cancellation all correct; 3-turn follow-up **not verified** (allowance exhausted after turn 1).
- Independent screening: **not run** (no genuinely withheld set was available; the existing eval is contaminated).

## E. Performance
Stage 7 (model resident, kernel route): table turns 2.8 / 4.1 / 5.6 s; prose 6.8 s; abstention 8.1 s; median simple ≈3.5 s (target ≤5 s). Generation dominates prose paths (4.5–6.5 s); table turns are compute-bound (1.3–1.5 s). Each kernel turn costs 2–3 generations (history rewrite on follow-ups) — a candidate to cut. No before/after comparison was measured; no optimization was attempted tonight.

## F. Assistant / orchestration
Envelope + helper + cancel hardening done; voice still has a separate conversation store; no cooperative Python-side inference abort (`inference_stopped: unverified`); `answer_outcome` is not in the `/v1/kernel/turns` reply and desktop UI shows no status label.

## G. Portability
Findings reported; isolated venv script exists but no real build (no wheelhouse, needs one-time network). Release workspace and Tauri debug builds, tsc and vite succeeded offline; `build-dev-preview.sh` NOT run. Remaining: shared venv symlinks/.pth, voice envs/models, Docling/RapidOCR caches, Qwen4.

## H. Verification (final, run by me)
- python tests/unit 5256 passed / 4 skipped / 0 failed.
- docket-proto 38 passed; docketd lib 93, tests/api 74 passed; tests/kernel 131 passed / **1 failed** (`mnemosyne::a_deadline_reminder_fires_once…`, also failing on clean HEAD per the ORCH agent; not caused by tonight's work).
- computer-control 63 passed. Voice runtime (54) and kivon (192) are agent-reported, not re-run.
- Note: `cargo test -p docketd --lib` initially failed with "could not find `turn` in `docket_proto`" — a stale-fingerprint artifact; `touch` of the proto sources fixed it. Sources were correct.
- Not run: `tests/integration`, GPU tests, desktop interactive launch, Windows/macOS.

## I. Resource consumption
- New ledger lines 55–150: **96 lines**, of which 4 (113–116, model `m-gen`) are spurious unit-test writes (no real model call) → 92 real generations; 0 failed. 4 of the 100 allowance unspent in ledger terms. File is canonical and untouched except appended.
- No downloads. No external transmission. Background processes: all started by me stopped (pgrep clean); pre-existing `ollama serve` untouched.

## J. Roadmap status
Contextual representation: SUBSTANTIALLY IMPLEMENTED (multi-row headers, year-only headers, units far above not handled) · Mixed table+prose: SUBSTANTIALLY IMPLEMENTED (English grammar, same document) · Semantic planning: PARTIAL (a078 invented filters; g4-type errors patched by rules) · Evidence completeness/citations: PARTIAL (deterministic only; semantic support unverified) · Injection defence: PARTIAL (rule-based, paraphrases can evade) · Unified orchestration: PARTIAL · Cancellation: PARTIAL · Voice: PARTIAL (unwired, mic-untested) · Computer control: PARTIAL (mock only) · Provider abstraction: SUBSTANTIALLY IMPLEMENTED (mock-tested) · Packaging/portability: PARTIAL · Independent qualification: NOT STARTED · Rust migration: NOT STARTED (by decision).

## K. Next concrete action
1. Re-measure with the model (needs a fresh allowance): v1 paraphrase injection, a078, and the follow-up sequence (d2/d3) — all unverified after INT-08.
2. Build a genuinely withheld, larger evaluation set before any accuracy claim.
3. Wire `answer_outcome`/`answer_checks` into `/v1/kernel/turns` and the desktop UI; wire `resolve_followup` and `PhaseMachine`/`TurnTiming` into live paths.
4. Run `docket structure-rebuild` on any existing library before using INT-03/04/07 features (builder v5).

Launch/verify: `tooling/launch/kernel.sh start --data <scratch> --cap N --gen-log research/ledgers/docket-generations.jsonl`; `./docket config`; python tests: `cd services/document-worker && PYTHONPATH=$PWD/src:$PWD/../../tooling/alpha .venv/bin/python -m pytest tests/unit -q`; Rust: `cargo test --offline --locked -p docket-proto -p docketd`.
