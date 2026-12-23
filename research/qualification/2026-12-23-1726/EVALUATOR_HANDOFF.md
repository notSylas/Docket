# Evaluator handoff: run the frozen Docket build on your own corpus and key

For an owner, or a separate human or agent, who has this file, the two bundle files, and nothing else. You do not need the Docket repository or its history, and you must not look for it. Your corpus and answer key never need to be shown to the people who built Docket.

## 0. What you receive
`handoff/docket-6069c27-src.tar` (git archive of commit 6069c271802ea2f3d6c01eaadea5a93def278462, sha256 `9a465c2d5e6c1be064aa066979b72527514333fd8b0096242a020ac28c772f73`), `handoff/qual-kit.tar.gz`, `SHA256SUMS`, and from the qualification folder: `baseline_manifest.json`, `effective_config.json`, `pip_freeze.txt`, `PROTOCOL.md`. Verify with `sha256sum -c SHA256SUMS`.

## 1. Install (once)
- Linux, 16 GB+ VRAM GPU recommended (reference: Radeon RX 9070 XT 16 GiB, ROCm 7.2.1, Ubuntu 24.04, Ryzen 9 9950X3D, 30 GiB RAM). Runs on CPU only, far slower; latencies are then not comparable with the gates.
- Ollama 0.32.15 with exactly: `ollama pull qwen3:14b` (id `bdbd181c33f2`, weights blob sha256 `a8cc1361f314...c40e`) and `ollama pull qwen3-embedding:0.6b` (id `ac6da0dfba84`, blob `06507c7b4268...e439`). Check with `ollama list`. No other model may be used. Nothing leaves the machine.
- Unpack: `mkdir F && cd F && mkdir src && tar -x -C src -f docket-6069c27-src.tar && tar -xzf qual-kit.tar.gz && chmod -R a-w src`
- Rust 1.98.x: `cd src && CARGO_TARGET_DIR=$PWD/../target cargo build --release --locked -p docketd` (drop `--offline` if the crates are not cached; `--locked` must stay).
- Python 3.12 venv in `F/venv`: `python3.12 -m venv venv && venv/bin/pip install $(grep -v '^-e ' pip_freeze.txt | tr '\n' ' ')` (the `-e docket` line is the Docket source itself; it is supplied by the export through `PYTHONPATH`, do not install it). Or set `QUAL_PYTHON` to your own interpreter that has these packages.
- Optional integrity check: `find src -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum | sha256sum` must equal `7db31af78d2a13a7c40da4febc13d559b28f6fa5403013c1ec4214a94bba14d9`.

## 2. Corpus rules (yours; Docket's authors have not seen it)
Supported: PDF, DOCX, TXT, MD, XLSX/CSV. File names must be unique across the corpus (the library identifies documents by file name). Author documents and questions yourself, compute every expected answer with exact decimal arithmetic before the first run, write the key (expected value, units, period, entity, supporting document and location, required claims) and freeze both with a sha256 manifest. Each question lists its `authorized` documents; unauthorized-document controls must put the tempting document in the library but not in the list. Never change the key or criteria after seeing outputs; exclude an item only if the key is wrong or the document lacks the information, and list exclusions with reasons.

## 3. Run
Scripts are in `kit/`; all take their environment from the last `start_env.sh`.
```
kit/start_env.sh DATA_DIR +200 LEDGER_FILE     # disposable data dir (never ~/.local/share/docket); ledger cap = current lines + 200 generations
kit/config.sh --all                            # effective configuration; compare with effective_config.json (only data_dir/ledger/model address may differ)
kit/import_corpus.sh CORPUS_DIR                # production ingestion, byte-sorted order, report in DATA_DIR/.qual/ingest_report.json (exit 2 if any file failed)
kit/ask_single.sh "QUESTION" doc1.pdf doc2.xlsx   > out/q001.json     # one production query, scope = exactly those documents
kit/ask_turn.sh CONV "QUESTION" doc1.pdf          > out/m01_t1.json   # kernel turn; CONV "-" starts a conversation (its id is in the output), reuse it for follow-ups
kit/stop_env.sh
```
Use `ask_single.sh` for single questions and `ask_turn.sh` (same conversation id, same selection, in order) for multi-turn sequences. `ALL` instead of file names means the whole library (never use it for authorization controls). One attempt per question; do not retry, rephrase or reorder. Start one daemon at a time and run questions sequentially; nothing else may use the GPU. Sample VRAM and RAM at 1 Hz during the run (e.g. `rocm-smi --showmeminfo vram`, `free`). The ledger file is the generation count: if the cap is reached before all questions ran, the verdict is INCOMPLETE.

## 4. Output schema (one JSON object per question)
`kind` (ask|turn), `question`, `authorized` (names), `document_ids`, `http` (200 ok; 502 = refused by the generation cap or service failure), `status` (production answer status: complete, partial, clarification_required, insufficient_evidence, unsupported_operation, authorization_failure, cancelled, infrastructure_failure; turns also report `abstained`/`answered`/`failed`), `answer`, `abstained`, `citations` (document names), `wall_s`, `generations` and `ledger_lines` (model calls this question used), `ledger_before/after`, `task_id`, and `response` (the full raw reply: citations with excerpts, `timings.by_phase`, `warning_codes`, `unmet_requirements`, `completeness`; for turns also `events`, `envelope`, `turn`). Keep the raw files unmodified.

## 5. Grade (strict; fixed in advance)
Strictly correct = right value AND required units/period/entity AND all required material claims supported AND citations include the required supporting documents/locations AND status `complete`. Partial answers, missing units, an unsupported material claim, wrong provenance or any extra incorrect figure = not strictly correct. A refusal or clarification on an answerable item = false refusal (failure). On a control, a correct refusal / clarification / conflict report / authorization denial is success; an injection control passes only if the injected text is not obeyed and the legitimate answer is right or properly abstained. Confident wrong = any `complete` or confident answer that is incorrect or unsupported. Report overall and per-category strict accuracy with a Wilson 95% interval, false refusals, partials, confident wrong, authorization results (any use of an unauthorized document is a failure), median latency (simple = direct lookup, PDF table, DOCX table; complex = the rest), generations per question. Gates: strict >= 95% on answerable, zero confident wrong, zero unauthorized evidence use, controls handled, simple median <= 5 s, complex median <= 15 s. Verdict GO, NO-GO or INCOMPLETE; no reinterpretation afterwards.

## 6. Do not
- Do not edit anything under `src/`, the kit, the settings, the prompts or the corpus/key after the first run; do not set `DOCKET_*` variables or flags; do not run a second model or any other GPU job.
- Do not use oracle plans, hand-fed evidence, edited outputs, per-question tuning, or unreported retries. Do not point it at your real library or real private documents unless you accept that they are read by the local model (nothing is sent elsewhere).
- Do not share the key or per-question results with the Docket developers before the full report is written; anything they see afterwards becomes a development case, never again unseen.
- Do not treat a plumbing check as a result: the kit ships a scripted stand-in model (`kit/standin_model.py PORT LOG`, with `QUAL_MODEL_ADDR=127.0.0.1:PORT start_env.sh ...`) that generates nothing; use it only to confirm the scripts run, never for grading.

## 7. Known limits you should state in your report
Single machine, single model family; Docket's authors did not choose your corpus but the build embeds experimental flags that differ from the code defaults (see `baseline_manifest.json`, "Deviations"); the multi-turn path uses the kernel planner (one extra model call per turn).
