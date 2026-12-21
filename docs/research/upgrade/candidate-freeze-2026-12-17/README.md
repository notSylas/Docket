# Docket post-sprint candidate freeze — 2026-12-17 (Asia/Kolkata)

This is a frozen development candidate for independent evaluation, not a qualified release. The first new-document result was **14/30 candidate versus 12/30 baseline**. The subsequently tuned **25/30** and assembled **36/42** are development results. No new independent questions were accessed, no further tuning was performed, and no production default was changed during this freeze. Historical answers were not regenerated.

## Candidate identity and configuration

Base: branch `feat/pdf-table-recovery`, commit `ebbd6f8` (full identity in `manifest.json`), plus the explicitly hashed working-tree source. A commit hash alone does not identify this candidate. `manifest.json` pins source, evaluation tooling, evidence artifacts, configuration snapshots and the installed daemon binary. `CHECKPOINT-SOURCES.txt` is an explicit future source checkpoint allowlist; it is not a staging instruction. No commit, push, merge, stash, clean or reset was performed.

`baseline-settings.json` contains every resolved Settings field from a clean DOCKET environment on this machine. `candidate-settings.json` differs in exactly these three fields:

| Setting / environment variable | Baseline / production default | Experimental candidate |
|---|---|---|
| `table_period_binding` / `DOCKET_TABLE_PERIOD_BINDING` | false | true |
| `planner_typed_schema` / `DOCKET_PLANNER_TYPED_SCHEMA` | false | true |
| `table_combine` / `DOCKET_TABLE_COMBINE` | false | true |

These are the three sprint opt-ins, although typed schema and combine already existed before this working-tree change. `table_recovery`, `table_source_bound`, `candidate_engine_enabled`, and `coverage_guard_enabled` remain false. Do not use `planner_probe.py table_recovery` as a substitute: that older arm enables a different flag combination. `table_replay.py` flags are also different namespaces: `REPLAY_FLAGS=PERIOD_BINDING,COMBINE` maps to TABLE flags; typed schema requires `TRACE_FLAGS=PLANNER_TYPED_SCHEMA` separately.

Common configuration: generation `qwen3:14b`; embedding `qwen3-embedding:0.6b`; table planner and rewrite models inherit generation. Context 8192, answer budget 4096, answer temperature 0.6 and thinking true; adaptive thinking remains true and can override eligible requests. Table planner temperature 0, thinking false, budget 384, at most 6 tables. Rewrite temperature 0, thinking false, budget 128. Retrieval top-k 12, pool 30. Structured evidence, table query, unified engine, source resolution, spreadsheet recovery, period context and deterministic citations are true. Compute stage and visual indexing remain false. No seed-based bitwise determinism is claimed.

Local model identity is pinned in `models.json`, including all manifest layer digests. Generation manifest SHA256: `bdbd181c33f2ed1b31c972991882db3cf4d192569092138a7d29e973cd9debe8`. Embedding manifest SHA256: `ac6da0dfba84a81fdbfbaf330198c33cd77c4cdfc53e8bc50eb581914a15621d`. This metadata identifies models installed at freeze time; historical result files did not attest immutable model digests per call. Do not download replacements or use remote inference. Missing local models or cached tokenizers are a setup failure, not permission to fetch them.

The full settings snapshots are exact for the frozen reproduction protocol. Exact historical runtime settings and source hashes were not captured for every pre-review generation, so those historical runs cannot honestly be attested as exact final-source runs. `parse_workers=4` is the resolved machine-dependent value pinned here. Worker environment values and socket/data paths are supplied explicitly by the evaluator tooling, not by a user library configuration.

## Ingestion

`ingestion.json` records stored scratch-library recipes read without modifying the libraries. First development library and trace copy: 4 sources, 9 READY versions, 64 chunks. New development library: 1 source, 6 READY versions, 43 chunks. Recipes: Docling 2.129.0, heading/sliding-window 200 words, overlap 40, 512-token cap; openpyxl 3.1.5 row chunking with period context v2 and 512-token cap; python-pptx 1.0.2 unit chunking with the same cap. Tokenizer `Qwen/Qwen3-Embedding-0.6B`, embedding batch 32. Full parser flags and limits are in the settings snapshots. Packages are recorded in `python-packages.txt` and Rust dependencies in the hashed Cargo.lock files.

Use a fresh scratch library for independent documents. Reindex alone does not reconstruct changed spreadsheet locators; ingestion of unchanged file hashes can skip parsing. The protocol below copies evaluator-owned documents, registers one source, and ingests once into a newly created library for each arm. This intentionally gives independent documents their own source topology rather than copying historical source IDs. Run heavy jobs sequentially. The old `demo/make-library.sh` deletes existing scratch data; do not invoke it for the freeze. The oracle import scripts touch old qualification specifications and are outside this assignment's permitted reproduction commands.

## Exact independent reproduction commands

Run from the repository root. Prerequisites are the existing backend venv, cached parsing/tokenizer assets, local Ollama serving the pinned models, and the pinned daemon binary. Do not install, pull or download anything as part of this protocol. Check `/api/tags` on `127.0.0.1:11434` against `models.json`; never configure a remote host. The supplied utility overrides OLLAMA_HOST to localhost and disables Hugging Face downloads.

```bash
PY="$PWD/backend/.venv/bin/python"
FREEZE="$PWD/docs/research/upgrade/candidate-freeze-2026-12-17"
"$PY" "$FREEZE/evaluator.py" verify
"$PY" "$FREEZE/evaluator.py" --help
```

The independent evaluator supplies `/absolute/evaluator/docs` and `/absolute/evaluator/questions.jsonl` locally. Questions are one JSON object per line: `id`, `question`, and optional `history` as an array of `{"question": ..., "answer": ...}` turns. Do not send those files to the sprint author or alter source after seeing them. Each arm must use the same document bytes and questions, with independent grading by the evaluator. Preserve full raw responses, abstentions, errors, missing cases, timing, citations and table metadata. An HTTP failure or missing answer is not a correct refusal. Agree scoring and arm order before running; perform no retries or tuning based on the answers.

Prepare sequentially; the directories must not already exist:

```bash
"$PY" "$FREEZE/evaluator.py" prepare --arm baseline \
  --work /tmp/docket-independent-baseline --docs /absolute/evaluator/docs
"$PY" "$FREEZE/evaluator.py" prepare --arm candidate \
  --work /tmp/docket-independent-candidate --docs /absolute/evaluator/docs
```

Start one arm in a dedicated terminal, preserving the foreground daemon process and its output:

```bash
"$PY" "$FREEZE/evaluator.py" launch --arm baseline --work /tmp/docket-independent-baseline
```

Wait for `/tmp/docket-independent-baseline/docketd.sock`, then run in another terminal:

```bash
curl --unix-socket /tmp/docket-independent-baseline/docketd.sock http://localhost/v1/status
"$PY" "$FREEZE/evaluator.py" evaluate --arm baseline \
  --work /tmp/docket-independent-baseline --cases /absolute/evaluator/questions.jsonl \
  --out /tmp/docket-independent-baseline/raw.jsonl
```

Stop that foreground daemon with Ctrl-C after its run. Repeat with the candidate:

```bash
"$PY" "$FREEZE/evaluator.py" launch --arm candidate --work /tmp/docket-independent-candidate
# In the other terminal, once the socket exists:
curl --unix-socket /tmp/docket-independent-candidate/docketd.sock http://localhost/v1/status
"$PY" "$FREEZE/evaluator.py" evaluate --arm candidate \
  --work /tmp/docket-independent-candidate --cases /absolute/evaluator/questions.jsonl \
  --out /tmp/docket-independent-candidate/raw.jsonl
"$PY" "$FREEZE/evaluator.py" verify
```

Use the same `--arm` for prepare, launch and evaluate. `evaluate` submits `/v1/ask` over the Unix socket and preserves each complete response; it does not grade. It never calls QueryService directly or substitutes a scripted planner. `launch` execs the real `voice-rd/build/docketd-target/release/docketd`, with `DOCKET_WORKER_CMD=<repo>/backend/.venv/bin/docket worker`, `PYTHONPATH=<repo>/backend/src`, `DOCKET_DATA_DIR=<work>/library`, `DOCKET_SOCKET=<work>/docketd.sock`, and `DOCKET_NO_HISTORY=1`. Explicit history supplied in requests still exercises follow-ups. All frozen Settings fields are exported with the three arm flags; inherited DOCKET variables are removed. None-valued optional fields use their identical source defaults. The endpoint uses only local Ollama.

The bundled binary is hashed, not added to the source commit inventory. If rebuilding is required on another machine, use `CARGO_TARGET_DIR="$PWD/voice-rd/build/docketd-target" cargo build --offline --release --manifest-path app/Cargo.toml -p docketd`; record the rebuilt binary hash as an evaluator runtime difference rather than claiming it matches the frozen binary. OS/toolchain differences can change binary hashes. Runtime startup was verified here on a new copy of the synthetic scratch library: HTTP 200, worker up, qwen3:14b, 64 chunks (`daemon-smoke.json`). No question or inference request was sent. Fresh independent ingestion and live scoring were deliberately left to the independent evaluator.

## Answer provenance and review boundary

`answer-provenance.json` lists every one of the 42 + 30 IDs and the contributing artifact, following the overwrite precedence in `voice-rd/bench/sprint_totals.py`.

All fresh model generations in those assembled totals predate the 12 review corrections. Post-review checks replayed stored planner/text outputs through corrected code; they were not fresh live planner runs. The 15 IDs in `pre_review_live_15` come from `planner_final.json` and were neither regenerated nor replayed after review. Other first-set rows are drawn from saved planner replay or `sprint_text.json`; new-set rows use saved planner replay plus the retained text records. `u20-payroll-wrong-year` is explicitly overridden to abstain in the assembly based on the reported final guard replay. The historical report describes those final replays; per-call historical source hashes/timestamps and a full immutable transcript for each intermediate review step do not exist in these artifacts. Do not infer them from modification times. The subsequent forecast-column regression correction is included in the final source, but no independent live rescore was made after it.

The fifteen retained daemon IDs are:

```text
sx-num-chai-jul25             sx-num-units-fy2526
sx-num-logistics-aug         sx-tbl-max-return
sx-tbl-capex-vehicles-aug     sx-tbl-return-jul
sx-scope-memo-q3-target      sx-scope-deck-q3-target
sx-multi-q3-target           sx-multi-sep-ontime
sx-multi-chai-share          sx-fu-sep-after-aug
sx-fu-return-rate            sx-fu-memo-same
sx-fu-rusk-jul
```

`development-totals.txt` reproduces arithmetic from already-used development artifacts without model calls. Baseline new-set `u09-sum` is missing and counted incorrect. The 25/30 result has 20 correct answers, 5 correct refusals, 4 false refusals and 1 wrong/incomplete answer. The first-score 14/30 includes 10 correct answers and 4 correct refusals. These totals must remain labeled development evidence.

## Explicit regression and remaining defects

Temporal integrity regression: `u20-payroll-wrong-year` asked for August 2024 salaries but received August 2025 evidence. A cited different-year row must never establish the requested year's figure; with period binding enabled the final guard withdraws that answer and abstains. Preserve `test_an_answer_citing_only_another_years_month_is_refused` in `backend/tests/unit/test_period_binding.py`, the original recorded answer in `evalset_text.json`, and the abstention override in `sprint_totals.py`. Its unit case also checks matching year, unspecified year and explicit two-year comparison, avoiding an indiscriminate refusal for any year wording. This is a regression requirement even when the tuned score no longer counts it wrong. This freeze reran that test file: **41 passed**.

Incomplete answer: `u29-unit-trap` requests salaries plus electricity usage but receives salary alone. It is wrong/incomplete, not a success. The candidate does not reliably ensure every requested component was addressed, nor does it turn incompatible units into a valid combined number. No fix was attempted during the freeze.

Follow-up calculator bypass: `QueryService.ask` only routes the unified/table path when trimmed conversation history is empty (`if unified_on and not trimmed`, `if table_on and not trimmed`). With history, rewriting and text/agent answering can bypass deterministic table execution. `DOCKET_NO_HISTORY=1` prevents persisted history; it does not remove explicit request history. There is no end-to-end KIVON qualification with the three settings. Preserve follow-up cases as development regression coverage rather than claiming this defect is fixed.

Other known limits: questions without an operation cue can miss table routing; month-as-column planning and same-month cross-file comparison can still fail; combining detail with an already aggregated summary can double count; text-path latency median 9.6 seconds/max 25.8 seconds in the historical 15-question daemon run misses the 5-second target. Typed schema validates structure, not completeness or every semantic choice.

## Backend failures: independently reproduced on both source versions

The historical complete suite log (`voice-rd/results/fullsuite.log`, hashed here) reports **4315 passed, 9 failed, 15 errors, 2 skipped** in 780.07 seconds. It is not green. This freeze did not rerun the whole suite; it reran the 24 problematic nodes with the relevant collection order on current code and an unchanged `ebbd6f8` source export, obtaining **9 failed, 15 errors, 777 deselected on each**. `current-failures.log` and `previous-failures.log` contain the node IDs and tracebacks.

Cause of all 9 failures: `tests/e2e/conftest.py` imports `backend/tests/e2e/harness.py` into the bare name `harness`; `test_e7_corpus_integrity.py` subsequently receives that cached module, which has no `corpus_integrity`. Cause of all 15 errors: after ingestion conftest collection, the bare import `from conftest import _alembic_config` in the PDF module resolves to `tests/unit/ingestion/conftest.py`, which does not provide that helper. These are collection-order collisions, not evidence that the PDF parser computations passed. No fixture, test import or implementation was corrected in this freeze.

Exact current reproduction, from `backend/` (the working directory matters):

```bash
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 .venv/bin/python -m pytest \
  tests/e2e tests/integration/test_table_engine_pdf.py tests/unit/ingestion \
  tests/unit/test_e7_corpus_integrity.py \
  -k 'test_e7_corpus_integrity or test_table_engine_pdf' -q --tb=short
HF_HUB_OFFLINE=1 .venv/bin/python -m pytest tests/unit/test_period_binding.py -q
```

The first command should exit 1. Local Ollama must be reachable for the root conftest's availability check; otherwise integration nodes are skipped and the result is 9 failures / 15 skips. The selected failing tests make no inference calls. Collection of e2e tests preloads the synthetic e2e harness, so the E7 harness/spec is not imported. Do not run the E7 module in isolation because it would import a sealed specification.

For the prior source, export only code into a fresh disposable directory, never switch this working tree:

```bash
PREVIOUS=$(mktemp -d /tmp/docket-freeze-previous-XXXXXX)
git archive ebbd6f8 backend app evals/e7_qualification/harness.py | tar -x -C "$PREVIOUS"
# From "$PREVIOUS/backend", use the existing absolute backend venv Python:
# PYTHONPATH="$PREVIOUS/backend/src" HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
#   /absolute/repo/backend/.venv/bin/python -m pytest <the same paths and -k above>
```

No sealed specification, question set or real user library is needed or permitted. The actual freeze reproduction used `/tmp/docket-freeze-ebbd6f8`, exported code files only, and explicitly set PYTHONPATH to that previous source. The retained full-suite log remains historical evidence, separate from this targeted reproduction.

## Repository preservation and checkpoint boundaries

All pre-existing tracked changes and untracked files remain in place, including the entire 21 GB `voice-rd/` tree and ignored local assets. Preservation here means left untouched, not that 21 GB of models/recordings were copied into a source checkpoint. No Git index operation was performed. `repository-state.txt` records the pre-documentation status; `manifest.json` records branch and commit. `preservation-check.json` verifies the pre-existing status entries and sprint diff stayed unchanged.

`CHECKPOINT-SOURCES.txt` explicitly names the sprint implementation files, period test, report 52, freeze documents/tooling, and source-only voice companion files. It excludes models, downloaded runtimes, caches, virtualenvs, generated data libraries, samples/recordings, credentials, held question files, binaries and evaluation results. Historical development evidence is separately hashed by the manifest and stays local; it is not a proposal to stage those results. Founder/pre-existing out-of-scope changes are excluded: `evals/dqc2/oracle_controls.py`, reports 23–51, unrelated dir02/h2a result files, and `#/docket.sqlite3`. `implementation.diff` contains only the eight tracked backend sprint changes. The two new backend files are captured by their own hashes. Do not use `git add .` or stage the entire untracked tree.

The candidate is frozen after these artifacts and verification. Implementation work stops here. A future change requires a new candidate identity and evaluation, with this candidate retained as evidence.
