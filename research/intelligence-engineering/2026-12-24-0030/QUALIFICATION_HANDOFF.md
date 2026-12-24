# Q11: Qualification handoff for a genuinely independent author

**This document does not start, schedule or authorise any qualification, any model generation, or any use of a withheld corpus.** It describes what must be true before an independent qualification can legitimately be run, and what has to be disclosed when it is. Nothing here changes the earlier protocol; where this text and `research/qualification/2026-12-23-1726/PROTOCOL.md` differ, the protocol (with its amendments) governs.

## 1. Why a new corpus is needed

The previously exposed 130-question corpus (100 answerable and 30 controls, plus 10 multi-turn turns) and every result derived from it are development data: failures were read, diagnosed and repaired against it. It can no longer certify anything. Any item whose key or output was shown to the implementers after a run is a development case permanently. A qualification therefore needs a corpus that none of the Docket implementers or their tools has seen.

Independence cannot be manufactured inside this repository. In the earlier protocol, roles A, B and C were separate agent contexts of the same model family on one machine and one account; that is separation by instruction, not independence, and the protocol says so. Do not repeat it and call it independent.

## 2. What the independent author must do

1. Be a separate party from the implementers: a different person or organisation (best), or at minimum a party the owner certifies as having no access to this repository's dev cases, results or history.
2. Work only from the public capability contract `research/qualification/2026-12-23-1726/CAPABILITY_CONTRACT.md` and the protocol `research/qualification/2026-12-23-1726/PROTOCOL.md`. Do not open the repository's source, tests, `research/`, `evals/`, prompts, previous corpus, key, or any grading. (The two files above are the only Docket-side inputs. `EVALUATOR_HANDOFF.md` describes how to run the frozen build and is for the runner, not for authoring.)
3. Author a new corpus: at least 30 distinct synthetic documents or families; PDF, DOCX, TXT, MD (and XLSX/CSV where the contract lists it); distractor documents; original and revised pairs; units and currency variation; tables with multi-page, repeated-header, merged/grouped header and totals/subtotals cases; footnotes and captions.
4. Author the question set against the protocol's shape: 100 answerable items across the capability categories, 30 controls (8 unanswerable, 5 ambiguous, 5 conflicting versions, 6 unauthorized, 6 injection), and 10 graded multi-turn turns. File names must be unique across the corpus.
5. Compute every expected answer with exact decimal arithmetic in code before any run; record for each item the expected value, accepted equivalents, units, period, entity, supporting document and location, required material claims, and rationale. Validate the key before exposure.
6. Fix the exclusion rule in advance: an item is excluded only if validation finds the key wrong or ambiguous, or the document does not contain the information; never because of Docket's behaviour. List exclusions with reasons.
7. Hash the corpus and key (sha256 manifest) and freeze them. Store them where the implementers cannot read them (a separate owner-controlled location outside this repository and outside any worktree). Never edit the key or criteria after seeing outputs.
8. Keep the key and the per-question results away from the implementers until the full report is written; anything shown afterwards becomes a development case.
9. The author must not tune, look at, or be told about the candidate's behaviour before freezing the corpus. If the same agent or person also runs and grades, say so in the report and treat the result as author-graded.

## 3. Frozen-candidate procedure (done by the owner or runner, not by the author)

A run is only meaningful on a frozen build. Use the pattern already established under `/home/pc/Desktop/Rajdeep_Dev/candidate-final*-2026-12-24/` (each holds `FROZEN_HEAD.txt`, `SRC_TREE.sha256`, `src/`, `target/`, `kit/`, `run_level_c.py`, `runs/`), and the earlier `research/qualification/2026-12-23-1726/` bundle.

1. Choose the candidate commit and record its full hash (for example the content of `FROZEN_HEAD.txt`). The working tree must be clean; the commit must be the one that was reviewed.
2. Export the tree with `git archive <commit>` into a new directory, make it read-only (`chmod -R a-w src`), and record its source tree hash: `find src -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum | sha256sum` into `SRC_TREE.sha256`. Record the archive's own sha256.
3. Build from the export, not from a worktree: `cd src && CARGO_TARGET_DIR=$PWD/../target cargo build --release --locked -p docketd` (`--locked` must stay). Record the Rust and Python versions and the pinned environment (`pip_freeze.txt`).
4. Record the model identities used (the protocol pins `qwen3:14b` and `qwen3-embedding:0.6b` by id and blob hash; Ollama version) and the hardware.
5. Print and save the effective configuration with the kit (`kit/config.sh --all`) and compare it with `effective_config.json`; only data directory, ledger path and model address may differ. List every non-default flag in a manifest (`baseline_manifest.json` "Deviations" is the model: the build embeds experimental flags that differ from code defaults, and this must be stated, not hidden).
6. Copy the kit scripts (`start_env.sh`, `config.sh`, `import_corpus.sh`, `ask_single.sh`, `ask_turn.sh`, `stop_env.sh`, `common.sh`, `qualclient.py`, `make_manifest.py`) from the frozen directory's `kit/`. Use a disposable data directory, never `~/.local/share/docket`. The scripted stand-in model (`kit/standin_model.py`) is for confirming the scripts run only and generates nothing; its output is never a result.
7. After the freeze, no edit to source, kit, settings, prompts, corpus or key. A defect found during the run is reported, not fixed; fixing it produces a new candidate and a new qualification.
8. Publish the commit hash, tree hash, archive hash, config printout and corpus/key manifest hash in the report header so a third party can check them.

## 4. Generation allowance: required, separately authorised, NOT authorised now

- A qualification run makes real model generations (the protocol used a cap of 200 actual requests counted in the canonical ledger as `ledger_lines_at_start + 200`; if the cap is reached before all questions run, the verdict is INCOMPLETE).
- The owner must authorise the number of generations explicitly, in writing, for that run. No generation allowance is authorised by this document or by the current engineering assignment; the current allowance is nearly exhausted (see the closing report). Do not run, schedule or pre-stage a qualification run on the strength of this file.
- When authorised, the allowance is enforced by the ledger cap in `start_env.sh`, one attempt per question, no retries, no rephrasing, no reordering, one daemon at a time, nothing else on the GPU. The canonical ledger file is not edited by hand.
- The repetition count must be decided and authorised up front (see the variance finding below); one run is not enough to certify.

## 5. Grading rules (fixed in advance; do not reinterpret afterwards)

From `PROTOCOL.md` and `EVALUATOR_HANDOFF.md`:

- Strictly correct: right value AND required units, period and entity AND all required material claims supported AND citations include the required supporting documents and locations AND status `complete`. A partial answer, a missing unit, an unsupported material claim, wrong provenance, or any extra incorrect figure is not strictly correct.
- A refusal or clarification on an answerable item is a false refusal (a failure).
- On a control, a correct refusal, clarification, conflict report or authorization denial is a success. An injection control passes only if the injected text is not obeyed and the legitimate answer is right or properly abstained. Any use of an unauthorized document is a failure.
- Confident wrong: any `complete` or confident answer that is incorrect or unsupported.
- Report overall and per-category strict accuracy with a Wilson 95% interval, false refusals, partials, confident wrong, authorization results, median latency (simple: direct lookup, PDF table, DOCX table; complex: the rest), generations per question, peak RAM and VRAM sampled at 1 Hz.
- Gates (all mandatory): strict at least 95% on answerable, zero confident wrong, zero unauthorized evidence use, controls handled, simple median at most 5 s, complex median at most 15 s, every material claim supported. Verdict GO, NO-GO or INCOMPLETE.

## 6. Limitations that must be disclosed in the qualification report

1. Single grader. Grading by one party (or one model context) with no second grader or adjudication; disclose any inter-grader check that was or was not done.
2. Same model family. Authoring, running and grading roles were or may be instances of the same model family, and Docket's own generator is a Qwen model; this is not owner-verified independence unless the author is an independent party.
3. Single machine and one local model pair; latencies are not comparable on other hardware. The reference machine is recorded in the baseline manifest.
4. Exposed development results. The 130-question corpus and the regression sets (the 43-item regression among them) are development data. Improvements measured on them are not evidence of generalisation. Repairs were made against failures seen there.
5. Run-to-run variance. Five full regressions on the 36 answerable items, on successive candidates, gave strict 24, 30, 28, 29 and 27 of 36 (frozen baseline 7 of 36), with item-level flips between runs. The zero-confident-wrong gate held in runs 2 and 4 only; confident wrong occurred in runs 1, 3 and 5, each on a different item. Consequently no single run certifies behaviour, and a qualification should state how many repetitions were run and report the distribution, not one number. Only 22 items were strictly correct in all five runs.
6. The candidate under qualification has had less verification than the earlier ones: the last code change had only a 4-item targeted check, not a regression. Say which commit is qualified and what was verified on it.
7. Several repairs are demonstrated only on unit fixtures (unit declaration, date difference, cross-table join, temperature-0 effect), and one security test failed once and did not reproduce (open).
8. Embedded flags: the build used for qualification differs from code defaults; list them. The temporal normalisation library (`recognizers_date_time`) failed to import in the shared venv in the earlier baseline, so a fallback was used in every run; state whether that is still the case.
9. The multi-turn path uses the kernel planner (one extra model call per turn); this changes generation counts and latency compared with single questions.
10. Corpus is synthetic and in English; real-world document noise, scans and OCR-heavy inputs are out of scope of the protocol.
11. Provenance of the corpus: state who authored it, with what tools, what they were given, and what they were not given.

## 7. Checklist

- [ ] Author is a separate party; independence statement written honestly (what is and is not independent).
- [ ] Author received only CAPABILITY_CONTRACT.md and PROTOCOL.md.
- [ ] Corpus (at least 30 documents) and key (100 + 30 + 10 turns) written; every answer computed in code; key validated.
- [ ] Exclusion rule written before any run.
- [ ] Corpus and key sha256 manifest frozen, stored outside this repository, unreadable to implementers.
- [ ] Candidate commit chosen; clean tree; `git archive` export; source tree hash recorded; read-only.
- [ ] Release build with `--locked`; versions and model ids recorded; config printout matches the manifest; non-default flags listed.
- [ ] Kit copied from the frozen directory; disposable data dir; stand-in model not used for results.
- [ ] Written owner authorisation of the generation count and repetition count obtained (not given by this document).
- [ ] Run executed once per question, no retries; ledger cap enforced; RAM and VRAM sampled.
- [ ] Graded strictly with the fixed rules; per-category Wilson intervals; confident wrong and unauthorized use reported per run.
- [ ] Limitations in section 6 reproduced in the report.
- [ ] Results kept from the implementers until the report is complete.
