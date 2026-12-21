# Docket × OpenSky: architecture and engineering research audit

Date: 2026-12-21. Read-only investigation. No Docket source, git state, library or model was touched. No tests, benchmarks or model generations were run. Nothing was committed.

**How to read the confidence labels.** `[SRC]` = read in source this session. `[DOC]` = stated in a repo document or report, not re-derived. `[NOTE]` = from the project memory notes of earlier sessions, whose underlying reports I did not re-open. `[INF]` = my inference. `[UNV]` = not verified.

---

## 1. Executive summary

1. **Docket is a document-intelligence system with an experimental agent layer attached. OpenSky is a desktop-control agent with no document intelligence at all.** They overlap in only three areas: voice turn-taking, model-provider handling and action safety. They do not compete on document question answering, which is where Docket's accuracy problem lives.
2. **Docket's accuracy gap is architectural, not a model limit.** With correct source evidence, qwen3:14b answered 10/10 diagnosed cases `[DOC doc 38 §4]`. The loss is upstream: the table path (LLM-written plan, lexical validator, per-layout extraction rules), route selection, and absent ambiguity/conflict handling. The latest independent evaluation (unseen set, evaluator-held) scored **15/30 baseline vs 17/30 candidate** strict, with 2 confident-wrong answers in each arm `[NOTE: ~/docket-indep-eval/REPORT.md, read this session — figures confirmed]`. The tuned-set gains (36/42, 25/30) did not generalize. The 95% requirement is nowhere near met, and nothing here lowers it.
3. **The repository is hard to reason about.** The checkout I inspected is `feat/pdf-table-recovery` at `d030b20` with 99 dirty entries. The agent kernel (`app/docketd/src/kernel/`, 0 tracked files), `voice-rd/`, and `research/m1…m8` are untracked here. Nine git worktrees exist. The work is split across worktrees and branches. Section 2 lists them.
4. **Orchestration is duplicated three ways:** the Python query classifier/unified router/LangGraph agent, the Python KIVON router in `voice-rd/kivon`, and the Rust daemon kernel. They solve overlapping "decide what to do with this utterance" problems with different rules.
5. **The best things in Docket are not the accuracy features.** They are: authorization enforced *before* evidence access (a ContextVar capability intersected at read entry points), a supervised worker with process-group kill and backoff, a private Unix socket, a typed-proposal agent kernel whose approvals run in a separate process, and an unusually honest evaluation culture (preregistration, quarantined sets, NO-GO verdicts).
6. **What OpenSky does better, and is transferable:** speculative local transcription timed inside the end-of-speech pause; "validate the whole batch, recheck focus/target after every wait, never auto-retry input"; fixture-based gates with a hard "zero wrong actions" bar; bundled loopback model servers with SHA-pinned downloads; a precise per-provider data-flow table. All of these are *concepts* to reimplement. None justifies importing Electron/JS code.
7. **Recommendation: Strategy 3 (modular consolidation), executed incrementally, with accuracy work gated by a fixed independent evaluator.** No rewrite. No OpenSky merge. Sections 16–18.

---

## 2. Repository inventory and inspected commits

| Item | Finding |
|---|---|
| Docket remote | `https://github.com/notSylas/Docket.git` `[SRC git remote]` |
| Primary checkout inspected | `/home/pc/Desktop/Rajdeep_Dev/Local_Agent`, branch `feat/pdf-table-recovery`, HEAD `d030b20c08e2…`, 99 modified/untracked entries (`git status --short \| wc -l`) |
| Worktrees (`git worktree list`) | `Local_Agent` d030b20 · `Docket` 59610c9 `refactor/monorepo-consolidation` · `Local_Agent-ascension` 1e99b86 `feat/m11-ascension` · `-checkpoint` c3584e4 `checkpoint/m1-m8-kernel` · `-convergence` 495403d · `-m91` a858f6d · `-mnemosyne` b634ec5 · `-renaissance` 59610c9 `feat/renaissance-tauri` · `-spectra` 1a953fd |
| **Canonical repo** | **Not determinable from git alone.** The kernel/voice/KIVON work was committed on other branches `[NOTE]`; this checkout holds it untracked. The `Docket` worktree is a deliberately uncommitted monorepo reorganization `[NOTE]`. A founder decision is needed (Q1, §21). |
| Docket size `[SRC wc]` | Python `backend/src` ≈71k lines (services 35k, infra 13k, interfaces 12.7k, eval 6.8k, core 2.6k); 249 backend test files. Rust: `docketd/src` 17.9k, `docket-app/src` 15.9k, `docket-proto/src` 2.3k, `voice-rd/runtime/src` 5.7k. KIVON Python `voice-rd/kivon` 3.5k. |
| OpenSky | `https://github.com/saadkamal/opensky`, **commit `910c29d84147333782562e6d37d8ab99e618a82f`** (2026-12-21, "Merge pull request #592"), v0.9.9. Cloned `--depth 1` into the scratchpad, **history not inspected** (1 commit). MIT licence. No install scripts or dependencies were run. |
| OpenSky size `[SRC]` | Electron app, ≈29k lines of JS in `app/` (`main.js` 3.5k, `i18n.js` 2.8k, `setup.js` 1.4k, `controls/guard.js` 1.2k), 101 files in `test/`, 10 Python helper files, CI in `.github/workflows` |

Not verified: the current GPU/ROCm/Ollama environment (`[UNV]`). Nothing in this report depends on it.

---

## 3. Docket functionality inventory

Status key: **A** active in the default path · **F** implemented, behind a flag (default off) · **E** experimental/research · **P** partial · **M** mock/fixture only · **X** planned.

| Capability | Status | Evidence |
|---|---|---|
| Import PDF/DOCX/XLSX/PPTX/TXT/MD/CSV/HTML/EML/MBOX | A | README "What Docket reads"; `infra/parsing/*` |
| Docling layout parsing, OCR, table repair/regrid | A | `infra/parsing/docling_wrapper.py`, `table_repair.py`, `table_regrid.py`; `pdf_table_repair=True` `[SRC config.py:96]` |
| Content-addressed original store, versions, evidence read | A | `infra/evidence/*` |
| Hybrid retrieval (FTS + vector, LanceDB) | A | `infra/retrieval/hybrid.py`, `infra/index/*` |
| Scope and per-question authorization | A | `infra/retrieval/authorization.py`, `services/query/authorization.py` |
| Fast path / agent path answering with citations | A | `QueryService._ask_fast`, `_ask_agent` |
| Unified router (heuristic route choice) | A (default `True`, comment says off) | `config.py:356` |
| Deterministic table engine (LLM-written plan → validated → executed) | A for numeric table questions | `QueryService._ask_table`, `services/tables/*` |
| Identity-first retrieval, KAG-lite entity graph, document layer | F | `documents_build=False`, `kag` flags `[SRC config.py:268-290]` |
| Claim verification | F (shadow, off) | `claim_verification_shadow=False` `[SRC :346]` |
| Typed planner schema, period binding, table combine, source-bound table view | F/E (all off) | `config.py:322,384,411,413`; doc 52 |
| Candidate engine (DIR-01/02) | E, off | `candidate_engine_enabled=False` `[SRC :332]` |
| Local inference (Ollama only) | A | `infra/inference/gateway.py` (`OllamaGateway`) |
| Rust daemon `docketd` (HTTP over Unix socket, tasks, worker supervision) | A | `app/docketd/src/*` |
| egui/eframe desktop app | A | `app/docket-app` (`eframe 0.37`, glow, x11/wayland) |
| Tauri/React KIVON window | P, separate branch | `Local_Agent-renaissance: app/kivon-ui/src-tauri` `[SRC ls-files]` |
| Agent kernel (typed proposals, approvals, Gmail, browser, workspace, memory) | E, off (`DOCKET_KERNEL=on`) | `app/docketd/src/kernel/mod.rs:1` |
| KIVON voice (VAD, wake, STT, TTS, AEC) | E | `voice-rd/runtime/src/*`, `voice-rd/kivon/*` |
| Read-only MCP server | A (secondary) | `interfaces/mcp.py` |
| Document removal, backup/restore, doctor | A | `services/sources/removal.py`, `services/backup.py`, `services/doctor.py` |
| Remote/authenticated inference | **X** (blocked by design today, §15) | `services/doctor.py:135-144` |
| Windows/macOS support | **X** | Unix sockets, `libc::kill`, README "Linux is the verified platform" |
| Human-verified voice, real Gmail, real keyring | **X / UNV** | `[NOTE]` M4-live, M11 |

**Configuration sprawl `[SRC]`:** `core/config.py` has ≈54 boolean settings (33 default `False`, 21 default `True` by `grep -c`). Several carry "EXPERIMENTAL, DEFAULT OFF" comments while the value is `True` (`unified_engine_enabled` :356, `explicit_source_resolution` :365, `spreadsheet_recovery_enabled` :374; also `adaptive_thinking_enabled` :187). The code is the truth; the comments are stale. Anyone reading the comments will misjudge the production path.

---

## 4. Docket architecture

### 4.1 Lifecycle `[SRC]`

- `docketd` `main.rs` reads `Config::from_env()` (all `DOCKET_*` env knobs, `config.rs:93-147`), installs SIGTERM/SIGINT handlers via `tokio::signal::unix`, and calls `serve()`.
- Socket: `socket.rs` creates a private directory, refuses symlinked dirs, removes a stale socket only if no daemon answers, binds a `UnixListener` with restrictive modes.
- Worker: default `DOCKET_WORKER_CMD="docket worker"` (a pipx-installed Python entry point). `worker.rs:367-378` spawns it in its own process group with `kill_on_drop`. Shutdown: SIGTERM to the group, grace period, SIGKILL (`:582-616`). Pings, backoff (500 ms → 10 s), soft advisory calls that do not kill the worker (`:553`), startup timeout 120 s, ask timeout 300 s, import stall watchdog 20 min.
- Health: `health.rs` periodic refresh (15 s), staleness at 3× interval.
- Desktop: `docket-app` (egui) starts or connects to the daemon through `docket-proto`'s client.
- Developer-path dependencies: the default worker command requires `docket` on `PATH`; the developer preview installer builds a private venv from a bundled wheelhouse (`packaging/install.sh`) and **requires Ollama and two models pre-installed**, Ubuntu 24.04 x86_64 only `[DOC packaging/KNOWN-LIMITATIONS.md]`. The only absolute home path I found in source is a test fixture (`app/browser/test_adapter.py:27`). Voice and kernel scripts (`app/*.sh`, `voice-rd/demo/*.sh`) are developer tooling and assume this checkout `[INF]`.
- Orphan handling: process-group kill covers worker children. An "orphaned daemon stuck-import" defect was recorded in doc 51 `[NOTE]`; I did not re-test it.

### 4.2 Ingestion `[SRC names, DOC behaviour]`

File discovery/ignore rules → parse pool (`parse_pool.py`) → format adapters (Docling for PDF/Office, `xlsx_wrapper/xlsx_chunker`, CSV, text, mail families) → table repair/regrid/section recovery → chunker (token-limited by the embedding tokenizer) → FTS + LanceDB vector index → structured evidence store (`structure_store.py`) holding tables/cells with locators → optional document layer/KAG entity graph (off).

### 4.3 Question answering `[SRC service.py:616-820]`

`QueryService.ask()`:

1. Classify FAST vs AGENT (`HeuristicQueryClassifier`) unless the caller forces a mode.
2. Resolve the caller's scope to authorized version IDs. Empty scope abstains without searching or calling the model.
3. If `semantic_recovery_enabled` (off): analytic follow-up resolution from conversation history (≈80 inline lines).
4. If `unified_engine_enabled` (on): `_unified_plan` picks a route heuristically (text / identity / structured clause / table / multi-document), optional coverage-guard decomposition (off).
5. If the route is TABLE: `_ask_table`: hybrid retrieve → load tables for authorized versions → **LLM writes a typed plan** → `check_plan` validation → `TableEngine` executes deterministically → answer built by code from cells with citations. If the plan is refused, the result is either a stated limitation or `None` (fall through to text).
6. Otherwise `_ask_agent` (LangGraph) or `_ask_fast` (hybrid retrieval → prompt fit → qwen3:14b with thinking → citation validation/repair → completeness/row checks).
7. Post: LaTeX normalization, tier coverage, citation grants, unified record, optional shadow verification.

`service.py` is 2,965 lines; `ask()` mixes routing, conversation rewriting, semantic-recovery gating and flag checks through repeated `getattr(getattr(self, "_settings", None), …)`. That is the structural cost of ≥33 experiment flags living in one method `[SRC, INF]`.

### 4.4 Is this KAG? `[SRC, INF]`

Not in the default path. The default is **hybrid RAG + a deterministic table executor + heuristic route selection**. The KAG-inspired parts (entity graph "KAG-lite", document layer, identity-first retrieval, structured evidence) exist but are flag-off and showed no held-out gain `[NOTE: E1 30 vs 38 of 46, keep off]`. The structured table store is the part closest to a knowledge representation. Calling the product "KAG-based" is currently aspirational.

### 4.5 Evidence and citation lifecycle `[SRC citations.py:67-114]`

`validate_citations` checks that bracket tags are exact substrings matching labels of retrieved chunks, flags unknown tags and uncited answers. **It tests existence, not support.** Doc 41 records d22 as "supported mechanically yet wrong". `source_check` and the claim-verification module add numeric/semantic checks, but claim verification is off by default.

---

## 5. OpenSky functionality inventory

Source-verified unless marked `[README]`.

| Capability | Evidence |
|---|---|
| Electron desktop bar, tray, global shortcut (Ctrl+Space), onboarding | `app/main.js`, `bar.js`, `setup.js`; README |
| Typed and voice commands; built-in local commands (scroll, open, label, click N, show numbers, workflows) | `app/commands.js`, `controls/numbers.js`, `workflows.js` |
| Voice: local Whisper (bundled on Mac/Windows, user-installed on Linux) or live models hearing audio | `app/speech.js`, `whisper.js`, `gemini.js`, `realtime.js`; docs/local.md |
| Models: ChatGPT via a local Codex process, OpenAI, Gemini Live, OpenRouter, Vercel, DeepSeek, TrustedRouter, any OpenAI-compatible server (Ollama, LM Studio, vLLM, Azure), bundled Qwen3-VL 2B GGUF via `llama-server` | `app/ai.js`, `providers.js`, `on-device.js`, `chat-completions.js`, `codex.js` |
| Desktop control: AT-SPI (Linux), native bindings via `koffi` (macOS/Windows), xdotool/wtype/grim, GNOME portal helper | `app/controls/{linux,mac,windows}.js`, `linux.js`, `gnome.js` |
| Separate sandboxed browser window with approved clicks | `app/browser/*`, docs/browser.md |
| Saved workflows with expectation checks, learned workflows | `app/workflows.js`, `workflow-learning.js` |
| Auto-update, signed Mac/Windows builds | `app/updates.js`, README |
| **Not present:** document ingestion, retrieval, knowledge store, numerical reasoning, memory beyond ≤8 history messages, **wake word** (grep for "wake" found nothing), own TTS (Live models reply with audio; playback code not traced `[UNV]`) |

Maturity: v0.9.9, maintainer-announced bug-fix freeze until 2026-12-31 `[SRC ROADMAP.md, AGENTS.md]`. A Windows 11 Smart App Control launch result is still outstanding. Linux speech is not bundled.

---

## 6. OpenSky architecture

Single Electron main process owns keys, models, controls and approvals; renderer windows (bar, setup, overlay) are sandboxed with narrow IPC (AGENTS.md "Isolation"). Per-OS controller objects implement a common interface (`screenshot`, `move`, `click`, `scroll`, `press`, `type`). Model clients (`codex.js`, `gemini.js`, `chat-completions.js`, `realtime.js`) implement one `act(steps)` contract. `controls/guard.js` sits between the model's steps and the controller.

Why this shape (`[INF]`): the product promise is "the user stays in control", so every input path is forced through one guard and one approval surface; Electron gives a cross-platform UI plus mic/screen capture; JS keeps the whole thing in one language.

---

## 7. Source-level execution traces

### 7.1 Docket: "What was Marigold Chai revenue in July 2025?" (typed)

`docketd` `/v1/ask` → worker `query.ask` → `ask()` → scope resolve → unified plan (TABLE) → `_ask_table` (retrieve, tables of authorized versions, LLM plan, `check_plan`, execute) → answer "… was 4725. [Revenue-FY2025-26.xlsx #chk_…]" built by code `[DOC voice-rd/INTEGRATION.md example]`. If `check_plan` refuses, control falls to `_ask_fast`/`_ask_agent` with the table route recorded.

### 7.2 Docket KIVON voice

Mic (`cpal`) → Silero VAD via `onnxruntime` (`vad.rs`, 512-sample windows, state reset after ≈1 s quiet) → streaming recognizer partials / Parakeet → wake check by transcript similarity to "hey <name>" (`wake.rs`: greeting list + fuzzy LCS similarity; the transcript is dropped when the phrase doesn't match) → risk check (numbers, dates, units, names held for confirmation) → `kivon` gateway (Python) → route rules (`router.py`: control/calc/inventory/weather/hybrid/web/documents/chat; local model only breaks ties) → documents go to `docketd /v1/ask` unchanged → validated answer text → TTS (Pocket/Supertonic via Python server) → playback with echo guard/AEC (`aec.rs`, `os_aec.rs`). Parity test: 16/42 typed vs 16/42 spoken on the same engine `[DOC INTEGRATION.md]`. Never human-tested `[DOC RC02_REPORT]`.

### 7.3 OpenSky: "scroll down" (local Whisper)

20 ms PCM16 blocks → `Speech.push` (`speech.js`): `isLoud` = mean-square power above 380² (a fixed energy threshold, not a neural VAD) → onset after 4 loud blocks → at 6 quiet blocks (`pauseBlocks − 7`) it starts Whisper on the audio so far (`hear(false)`, ≤2 attempts, clips ≤150 blocks = 3 s) → at 13 quiet blocks (260 ms) `decide()`: if the transcript is a *complete built-in command* (`complete(text)`), end the turn and run it locally; otherwise wait up to 60 blocks (1.2 s) of quiet before the model route. Speaker resumes → transcript discarded. Author's measurement: 266 ms median from last voiced block to first changed pixel, synthetic audio, one M3 Max, offscreen window `[DOC docs/fast-voice.md]`.

### 7.4 OpenSky: model-driven action

`chat-completions.js` loop (≤20 rounds, 90 s per request): send text + screenshot (+ control hints) → expect exactly one `desktop` tool call with a `steps` array of 1–8 steps (`commands.js maxSteps = 8`) → reject duplicate call IDs, unsupported tool names, steps returned as text → `view.resolve()` then `view.act(steps)` → `Guard` validates the whole batch, checks target/focus/cancellation after waits, requires human review for clicks/typing/non-safe keys (`needsReview`), checks expected state change, and returns "No visible change… Do not repeat this input or assume it worked" when uncertain → tool result goes back to the model.

---

## 8. AI models and dependency inventory

### Docket `[SRC]`

| Role | Component | Mandatory | Replaceable |
|---|---|---|---|
| Generation, planning, rewrite | `qwen3:14b` via Ollama (`gen_model`, config.py:56) | yes | gateway Protocol exists, but only `OllamaGateway` is implemented |
| Embeddings | `qwen3-embedding:0.6b` (:57) | yes | same |
| Layout/table/OCR | Docling (PyTorch), RapidOCR | yes for PDF/Office | no abstraction |
| Vision description | Ollama vision model, only if `visual_index_enabled` | no | – |
| Agent graph | `langgraph`, `langchain-ollama` in `pyproject.toml` | yes (agent path) | bypasses the gateway Protocol `[INF]` |
| Voice (R&D) | Silero VAD (ONNX), Parakeet-TDT 0.6B int8 (sherpa), Whisper small.en, Pocket/Supertonic/Kokoro TTS, smart-turn model present on disk | no | models in `voice-rd/models` |
| Store | LanceDB, SQLite/SQLAlchemy+Alembic | yes | – |

### OpenSky `[SRC ai.js, on-device.js, package.json]`

Model IDs are quoted as written in the source and were **not independently verified to exist**: GPT-6.1 Terra / 6.2 Sol / 6.3 Astra, GPT Realtime 2.1, Gemini 4 Live / 3.8 Live / 4 Neon, Claude Haiku 5.5 (via routers), DeepSeek Flash. Local: Qwen3-VL-2B-Instruct Q4_K_M GGUF + mmproj (SHA-256 pinned, Hugging Face revision pinned) in a bundled `llama-server` (`--offline --no-webui --ctx-size 8192 --parallel 1`); Whisper `base` (148 MB) via whisper.cpp on loopback with a random port and secret path. Runtime npm deps are five: `electron-updater`, `koffi`, `tesseract-wasm`, `@tesseract.js-data/eng`, `ws`. Providers are fully swappable; no provider key ships; `OPENSKY_CUSTOM_BASE_URL` supports any OpenAI-compatible endpoint with HTTPS-for-remote, redirect rejection and a private-network warning. VAD is energy-based; no wake word; no embedding model.

---

## 9. Comparative architecture matrix

"n/a" = the projects solve different problems. No winner is forced.

| Category | Docket | OpenSky | Conclusion |
|---|---|---|---|
| Core architecture | Rust daemon + Python worker + egui; separate Rust voice runtime, Python KIVON, Rust kernel | One Electron main process, per-OS controllers | Docket has more process boundaries and more duplication; OpenSky is simpler because its scope is narrower |
| Lifecycle | Supervised worker, process-group kill, backoff, health, socket hygiene `[SRC]` | Electron lifecycle, child servers on loopback exit with the app `[DOC]` | Docket's supervision is stronger; keep it |
| Agent orchestration | Typed proposal → validate → provenance → policy → tool (kernel, off) | Single `desktop` tool, steps batch, guard `[SRC]` | Kernel is the more principled design; OpenSky's is far more exercised in practice. **Neither is shown reliable by real-user evidence.** |
| Model abstraction | Protocol + Ollama only; doctor blocks non-local host | Provider table + OpenAI-compatible + local | OpenSky is ahead |
| Voice pipeline | Rust: cpal, Silero, STT, AEC, TTS, wake by transcript; R&D | Renderer 20 ms blocks, energy VAD, Whisper, Live models; no wake/TTS | Docket has more components; OpenSky has measured timing and shipped reliability |
| Endpointing | VAD + R&D smart-turn model (usage `[UNV]`) | Content-aware pause: 260 ms for whole local commands, 1.2 s otherwise, speculative STT | OpenSky's idea is the transferable one |
| Computer control | Kernel apps/browser/workspace adapters; mostly fixtures `[NOTE]` | AT-SPI/native/portal/xdotool, numbered controls | OpenSky is real; Docket is prototype |
| Action verification | Runtime-assigned status, provenance `[SRC mod.rs:1-5]` | Readback of scroll direction, field change, state flip, "no visible change" notices | OpenSky is more concrete |
| Document intelligence | Full pipeline | none | n/a |
| Knowledge representation | Structured evidence store; KAG-lite off | none | n/a |
| Retrieval | Hybrid FTS+vector, identity/scope | none | n/a |
| Numerical reasoning | Deterministic table engine | none (a calculator task in a fixture) | n/a |
| Memory | Conversation + (kernel) stored actions `[NOTE]` | ≤8 messages | Docket richer, mostly unproven |
| Context management | `_fit_prompt`, evidence budgets | Screenshots + hints, unchanged-screen notes | Different problems |
| Accuracy safeguards | Abstention, scope, citation existence check; support check off | Zero-wrong-action fixture gate | Docket's *mechanisms* are richer; OpenSky's *gate* is stricter and enforced in CI |
| Permission enforcement | Pre-retrieval version capability `[SRC]`; kernel approver process | Guard + local approvals; model cannot self-approve | Both good; different surfaces |
| Security docs | Limited (`KNOWN-LIMITATIONS`) | Detailed per-provider data-flow table | OpenSky ahead |
| Failure recovery | Worker backoff, stall watchdog | Retry connection once before input; never retry input | Both sensible |
| Cancellation | Cancel tokens, process-group kill | Stop cancels pending work, input guard | Comparable |
| UI | egui + experimental Tauri | Electron + design system with tests | OpenSky more polished; Docket has two UIs |
| Concurrency | tokio, one-generation gate with priority/aging `[SRC gate.rs]` | Single main process | Docket's gate is well thought out |
| Resource efficiency | CPU Docling in-process, 14B model | 2B local model option | Different |
| Extensibility | Many flags, Protocol gateway | Provider table | Docket extensible but cluttered |
| Cross-platform | Linux only `[SRC]` | Mac/Windows/Linux, signed | OpenSky far ahead |
| Installation | Dev-preview tarball, needs Ollama + models | DMG/EXE/AppImage, auto-update | OpenSky far ahead |
| Remote inference | Blocked/unsupported | Yes | OpenSky ahead |
| Testing maturity | 249 backend test files, rich evals, but gates not met | 101 test files, CI, fixture gates met | Different bars; OpenSky's are *passing*, Docket's are honest about failing |
| Maintainability | 2,965-line service, 54 flags, 9 worktrees | Large `main.js`, strict contribution rules | Both have large files; Docket has far more branching state |
| Licensing | Repo has `LICENSE` `[UNV: type]` | MIT | MIT is compatible with reuse |

---

## 10. Docket accuracy root-cause analysis

Historical figure supplied by the founder: 43/70 (61.4%) mechanical on unseen answerable questions. I could not locate that figure in the repo (grep for "43 of 70" found only unrelated JSONL); treat as `[UNV]`. The best evidence I could read:

| Evidence | Result |
|---|---|
| Doc 41 (30-question checkpoint, 100-set stopped) | 20 mechanically correct, 10 failures, 2 confident wrong; NO-GO |
| Doc 51 diagnostic | 8/27 strict, 17 false refusals via table path `[NOTE]` |
| Doc 52 | 12 → 14 on a fresh set of 30; 25/30 only after tuning on it |
| Independent eval (read) | baseline 15/30, candidate 17/30, p=0.5; controls 12/15 both; confident wrong 2 each; 0/3 restricted-doc leaks |
| Doc 38 ceilings | Qwen with oracle evidence 10/10; correct plan accepted by validator 0/8 |

### Findings (P = priority from §12)

| # | Issue | Location | Root cause | Origin | Addressed? | Systemic? | Confidence |
|---|---|---|---|---|---|---|---|
| A1 | **Plan validator refuses correct plans** (digit tokens like "S&P 500", "July 1", "percent change") | `services/tables/question.py`, `plan.py` (`check_plan`), doc 38 | Lexical rule cannot tell identifier from constraint | Implementation/architecture | Partly: later work moved to role-based validation, typed schema (flag off) | Systemic: independent eval still shows "value not in the question" | High |
| A2 | **LLM writes the plan** against a table view; plans equal an oracle only 3/20 | `QueryService._plan_call`, doc planner-recovery `[NOTE]` | Free-form plan generation; filters copy cell values into column slots, invented column names | Architecture + model | Source-bound view tested, no live gain; DIR-01/02 candidate engine tested, not adopted | Systemic | High |
| A3 | **Table headers/structure lost at extraction** (caption row taken as header; repeated row labels across blocks; sub-header stored as data) | `infra/parsing/table_repair.py`, `structure_tabular.py`, `table_sections.py` | Per-layout heuristics | Data quality + implementation | Partly (XLSX period context, regrid); did not generalize to EIA/BEA layouts (doc 41) | Systemic: "rules learned from one file layout at a time" (doc 52) | High |
| A4 | **Prose questions routed to the table path** and refused (a10, a12) | `services/query/unified.py` route heuristics | Heuristic router + "final limitation" rule too broad | Implementation | `_EXPLANATION` bypass only under `semantic_recovery_enabled` (off) | Isolated→systemic when flags off | Medium |
| A5 | **Unsafe numeric fallback**: text path counts the 12 retrieved chunks (q15 said 12 for 76) | `ask()` fall-through | Refusal on table path falls to prose generation | Architecture | Policy `semantic_table_request` (off) | Systemic | High |
| A6 | **Ambiguity and conflict are answered, not surfaced** (c08 notice period; conflicting 454 vs 418 refused) | evidence presentation; `table_alternatives`, `answer_source_conflict_note` (off) | No first-class "multiple valid readings" outcome | Architecture | Flag-gated, tuned on dev controls; failed independent set | Systemic | High |
| A7 | **Incomplete question silently becomes a calculation** (c28 "total for March") | `table_combine`/period binding, candidate arm | Binder fills unstated entity | Implementation | New regression in candidate | Isolated, severe | High |
| A8 | **Document selection by name/date** (q22 FOMC Jan vs Mar; BEA release) | `documents/routing.py`, `explicit_source_resolution` | File-name words don't equal titles/dates | Implementation | `explicit_source_resolution` now True; BEA d20-d26 still failed | Systemic for multi-doc (0/6 cross-doc in doc 51) | Medium |
| A9 | **Retrieval picks repeated running headers** over the title chunk (q23) | `infra/retrieval/hybrid.py` | No metadata-aware chunk for "title of" | Implementation | Identity-first (off) | Isolated | Medium |
| A10 | **Citation existence ≠ support** | `citations.py:validate_citations` | Substring match on labels | Architecture | Claim verification is off | Systemic | High |
| A11 | **Evaluation methodology** | evals, AI-assisted grading | Dev sets repeatedly exposed; grades AI-prepared, no human verification | Methodology | Preregistration, quarantine, independent evaluator: good practice | – | High |
| A12 | **Model limits** | qwen3:14b | Not a primary cause (oracle 10/10); noise and distractors cost 1/2 on q18 | Model | – | Minor | Medium |

**Which are architectural?** A1, A2, A5, A6, A10 and, in aggregate, A3. A model change would not fix them. The one repeated lesson across docs 38, 46, 52 and the independent run: the system learns rules from the layouts it has seen. That is a representation/binding problem, not a retrieval or generation problem.

**Do historical mechanisms remain?** Yes. The default path still has A1, A5, A10; the fixes are behind flags that failed to generalize.

---

## 11. OpenSky reliability analysis

What it measures `[DOC docs/desktop-benchmarks.md]`: fixture-driven cases where the *test app* records what it received; success claimed by the agent cannot pass a case; gate = all cases pass, zero wrong actions, zero false pauses. Scenarios cover stale targets, duplicate labels, approval-time focus change, ignored clicks, superseded captures, replay after layout change. Speech accuracy: a 12-command Whisper test (`base` 8/12, `small` 10/12 `[DOC local.md]`). Pointing: 7 controls, Qwen3-VL 2B 7/7 median 1.14 s `[DOC latency.md]`.

Limits (their own statements, accepted): single machine, synthetic audio, native accessibility and approvals simulated in the harness, Windows/Mac/Linux behaviour needs separate verification.

**Transferability to Docket's QA:** the *gate design* transfers (separate "what the system claims" from "what the test oracle observed"; zero-tolerance categories). Its mechanisms do not: computer-control success is not document QA accuracy.

---

## 12. Architectural limitations and technical debt

| Pri | Finding | Evidence |
|---|---|---|
| **P0** | Default path can emit confident wrong answers on ambiguous/incomplete questions and via text fallback after table refusal | Independent eval c08 both arms; doc 38 q15; doc 41 d22, e09 |
| **P0** | "Citation present" is treated as grounding in the default path; support check off | `citations.py:67-114`; `claim_verification_shadow=False` |
| **P1** | Three orchestration layers with overlapping routing | `query/unified.py`+`classifier.py`; `voice-rd/kivon/router.py`; `docketd/src/kernel/*` |
| **P1** | Table path generalization failure | docs 38/51/52, independent eval |
| **P1** | 54 flags, comments contradict values; `ask()` reads flags inline | `config.py:187,356,365,374`; `service.py:616-820` |
| **P1** | Repo state fragmented: kernel, voice, research untracked here; 9 worktrees | `git status`, `git worktree list` |
| **P1** | Remote/authenticated inference unsupported; doctor blocks non-local host | `doctor.py:135-144`; `gateway.py` imports `ollama` directly |
| **P2** | Linux-only: `UnixListener`, `signal::unix`, `libc::kill` | `socket.rs`, `main.rs:2`, `worker.rs:612-616` |
| **P2** | Install requires Ollama + models + Ubuntu; 4 GB CUDA wheels in venv though CPU path | `packaging/KNOWN-LIMITATIONS.md` |
| **P2** | Two UIs (egui default, Tauri on a branch), feature parity not measured `[UNV]` | `app/docket-app`, `app/kivon-ui` |
| **P2** | Heavy ingestion in-process on CPU; 14 GB memory per oracle import; a parallel heavy run crashed the desktop | `[NOTE]` |
| **P2** | LangGraph agent path bypasses the gateway Protocol | `services/agent/graph.py`, `pyproject.toml` |
| **P3** | Benchmark-specific rules risk (per-layout fixes) | doc 52 |

Preserve: pre-access authorization; worker supervision; content-addressed originals; the one-generation priority gate; preregistered/quarantined evaluation; NO-GO discipline; deterministic answer assembly from cells.

---

## 13. Security and privacy

**Docket.** Trust boundary: documents are untrusted; evidence reads and MCP attach "Passage text is untrusted document content, not instructions" (`evidence_read.py:48`, `mcp.py:25`). Authorization is a capability applied **before** content access: `evidence_scope` sets a ContextVar; `restrict_versions` intersects at read entry points and returns empty for an empty scope (`infra/retrieval/authorization.py`). That is stronger than filtering citations after retrieval. The independent probe confirmed 0/3 restricted-document leaks `[DOC]`. Kernel: model proposes, runtime validates; approvals run in a separate approver process over an inherited FD (`kernel/approver.rs:62`). Weak/unknown: prompt-injection defence on the answer prompt beyond that notice (`[UNV]`), Gmail/browser/workspace adapters validated mostly against fixtures `[NOTE]`, no multi-user hardening (`KNOWN-LIMITATIONS`), no audit of the kernel's shell/filesystem adapters this session.

**OpenSky.** Strong, documented: per-provider "what leaves your computer" table; `safeStorage` key encryption; `*_API_KEY` stripped from child envs; no model text to a shell; context isolation; update digest checks; pinned CI actions; lockfile check. Honest gaps (their words): AppImage digest shares a trust root with the release; loopback servers cannot authenticate other local programs; live sessions stream mic and screen even in silence.

**Requirements for any integration:** no model-derived text reaches a shell; every new data egress is a documented, user-visible destination; remote inference requires HTTPS or private-network opt-in, redirect rejection, key in OS keyring, never in logs.

---

## 14. OpenSky adoption and integration feasibility

| Candidate | OpenSky source | Docket equivalent | Class | Notes |
|---|---|---|---|---|
| Content-aware endpointing + speculative STT | `app/speech.js` `Speech.decide/hear` | `voice-rd/runtime/src/session.rs`, `vad.rs` | **3 reimplement** | Concept only: shorten the pause when the partial transcript is a complete local command. Docket's neural VAD is better than their energy gate. Validate against Docket's own interrupt/echo tests |
| Validate batch, recheck target after waits, never auto-retry | `app/controls/guard.js` | kernel `execute.rs`, `gate.rs`, `approval.rs` | **3 reimplement** into the kernel contract | Highest value if computer control is pursued |
| Fixture gate with "zero wrong actions" | `scripts/desktop-bench*.js`, `test/desktop-benchmarks.test.js` | evals harnesses | **3** | Apply the idea to kernel actions |
| Linux AT-SPI helper | `app/controls/linux.js` (inline Python with dbus/Xlib, privacy regex) | none (kernel apps adapter is fixture-based) | **5 investigate**, maybe **2 adapt** (MIT) | Wayland/X11 coverage unverified |
| GNOME portal helper | `app/gnome.js`, `gnome-portal.py` | none | **5** | Needed for Wayland if Docket controls the desktop |
| Provider table + custom-endpoint rules | `app/ai.js`, `connections.js` | `OllamaGateway` only | **3** | Implement OpenAI-compatible gateway + the redirect/TLS/private-net rules |
| Bundled loopback servers with pinned digests | `app/on-device.js`, `scripts/llama.js`, `whisper.js` | none | **3** | Pattern for shipping local inference without Docker |
| Data-flow documentation | `SECURITY.md` | none | **3** | Cheap, high value |
| Electron shell, `koffi` native bindings, i18n | – | egui/Tauri | **6 reject** | Wrong language and runtime |
| Whole-codebase merge | – | – | **6 reject** | No source-backed benefit |

Recommended boundary: **architectural inspiration plus a small number of reimplemented components behind Docket's existing kernel tool interface.** If a Linux AT-SPI adapter is ever reused, run it as an isolated helper process with a narrow typed protocol; MIT permits it with attribution.

---

## 15. Portability and deployment strategy

Verified blockers: Unix sockets and Unix signals in the daemon; pipx/venv-based worker; Ollama as an external prerequisite; doctor refusing non-local `OLLAMA_HOST`.

| Mode | Feasibility | Required changes |
|---|---|---|
| **A fully local** | Works today on Ubuntu | Packaging only |
| **B hybrid (local app+index, remote inference)** | Feasible, small | An `InferenceGateway` implementation for an authenticated HTTP endpoint (Ollama behind a reverse proxy, or OpenAI-compatible); settings for base URL, TLS, token in the OS keyring; relax `doctor` to an explicit "remote inference" consent state; **make the data-flow table explicit: prompts and retrieved passages leave the machine**; verify embeddings stay consistent (same embed model/version server-side) |
| **C central enterprise** | Large | Multi-user auth, per-user authorization enforced server-side, shared library, audit log, TCP/TLS in place of Unix socket |

Packaging options (`[INF]` unless noted): a Tauri bundle with the Rust daemon as a sidecar (Tauri documents sidecars: https://v2.tauri.app/develop/sidecar/) and a **python-build-standalone** runtime with a `uv`-resolved locked environment (https://github.com/astral-sh/python-build-standalone, https://docs.astral.sh/uv/) is the simplest path that avoids asking users to install Python/Rust/Node/Docker. PyInstaller/Nuitka are poor fits for Docling+PyTorch (size, hidden imports) `[INF, untested]`. Docker Compose is appropriate only for Mode C. The wheelhouse + checksum installer already in `packaging/` is a good seed for reproducible builds. Windows needs named pipes or loopback TCP with a per-session token to replace the Unix socket. OpenSky's bundled-server pattern (random loopback port, secret path, SHA-pinned model download, `electron-builder` signing) is the relevant precedent; its updater is Electron-specific and not reusable.

Do not make Docker mandatory for desktop users.

---

## 16. Alternative architecture proposals

| | **1 Incremental** | **2 Selective OpenSky-inspired** | **3 Modular consolidation (recommended)** |
|---|---|---|---|
| What | Keep structure; fix A1–A10 | Add endpointing/guard/computer-control ideas | Define 5 modules with contracts: **Evidence/Intelligence**, **Agent kernel**, **Voice**, **Inference gateway**, **Shell/UI**; one router |
| Advantage | Lowest risk | Improves KIVON feel | Removes duplicate routing, makes flags a small number of profiles, enables Mode B |
| Disadvantage | Flags and duplication persist | Does nothing for accuracy | Needs a repo-state decision first; migration work |
| Effort | Medium | Medium | Medium-large, staged |
| Accuracy | Possible but unproven | None | Indirect: one routing path, one evaluator |
| Security | Unchanged | New control surface to harden | Clear boundaries |
| Portability | Unchanged | Unchanged | Enables Windows/macOS later |
| Risk | Repeats the per-layout tuning loop | Distraction from the 95% blocker | Refactor regressions; mitigated by freezing behaviour with the independent evaluator |
| Experiments needed | Per-stage ceiling analysis | Endpointing A/B on recorded audio | Route-equivalence tests across old/new path |

Recommendation rests on: duplicated orchestration (§12 P1), the evidence that accuracy gains tuned on dev data do not transfer (§10), and the absence of any evidence that OpenSky mechanisms affect document QA. A rewrite is not justified: the supervision, authorization and store layers are sound.

---

## 17. Recommended future architecture

**Principles:** (1) one request router; (2) intelligence engine is a library with a typed contract (`AskRequest` → `AskResult` with typed evidence, outcome ∈ {answer, abstain, ambiguous, conflict}); (3) the agent kernel calls the engine as a tool; (4) voice is a thin front-end speaking to the same API; (5) inference behind one gateway; (6) accuracy features land as *profiles*, promoted only by the independent evaluator.

**Rust:** daemon, supervision, IPC, kernel policy/approval, voice runtime, desktop shell. **Python:** parsing, indexing, table engine, retrieval, claim verification (it depends on Docling/PyTorch/LanceDB). **Modularize:** inference gateway (add OpenAI-compatible/authenticated), router, feature profiles. **Consolidate/remove (after parity checks only):** the Python KIVON router into the kernel's typed proposals; duplicate UI once Tauri/egui parity is measured. **Local:** parsing, index, evidence, authorization, VAD/STT/TTS. **On-prem server:** model generation/embedding (Mode B), optionally the whole engine (Mode C).

### Accuracy research directions (hypotheses, not findings)

| Direction | Failure it targets | Already tried? | Why it might differ | Cost/risk | Evidence status |
|---|---|---|---|---|---|
| Ingest-time **normalized fact table** (entity, measure, period, unit, value, locator) with a *closed vocabulary per table*; the LLM only fills slots from that vocabulary | A1, A2, A3 | Partly: H1 semantic foundation, candidate engine (flags off, gains tuned/non-generalizing) | Moves binding from free-form plan to a constrained choice | Medium; needs a held-out layout set | Hypothesis |
| **Per-stage ceiling decomposition** on the independent set (retrieval hit, table selected, headers right, operands right, operation right) | Locate the loss before any new feature | Partly in doc 38 on 24 questions | Applies to *unseen* data | Low | Needed first |
| First-class **ambiguous/conflict outcome** with all candidate answers and sources | A6, A7 | Flag-gated, failed independent controls | Make it a product outcome, not a refusal tweak | Low-medium | Hypothesis; controls exist |
| **Claim-level support check on by default** (existing module) restricted to numeric/entity claims | A10 | Shadow mode exists | Use it to *block* unsupported numerics, not as another generic verifier | Low; latency | Needs measurement on independent set |
| Refuse prose fallback for numeric questions after table refusal | A5 | `semantic_table_request` (off) | Removes the confident-wrong path | Low | Supported by q15 |
| Layout-aware PDF table models, hierarchical doc structure | A3 | Docling in use | Evaluate against EIA/BEA layouts specifically | Medium | Hypothesis |
| GraphRAG/KAG at scale | multi-document | KAG-lite off, no gain | Only if cross-document entity binding is the measured loss | High | Not recommended now |

Background references (cited from knowledge, **not re-fetched this session**): KAG https://arxiv.org/abs/2409.13731 · Docling https://arxiv.org/abs/2408.09869 · Binder (neural-symbolic table QA) https://arxiv.org/abs/2210.02875 · Program of Thoughts https://arxiv.org/abs/2211.12588 · GraphRAG https://arxiv.org/abs/2404.16130 · Self-RAG https://arxiv.org/abs/2310.11511 · Silero VAD https://github.com/snakers4/silero-vad. None guarantees 95%.

Do not add another generic LLM verifier or reasoning pass; do not repeat the exposed-set tuning loop.

---

## 18. Prioritized roadmap (not started)

| # | Work | Evidence | Benefit | Risk | Validation |
|---|---|---|---|---|---|
| 0 | **Decide canonical repo** and tracked status of kernel/voice/research | §2 | Everything else depends on it | Low | `git status` clean on one mainline |
| 1 | Freeze an **independent evaluator** (held outside repo, human-checked references) as the only promotion gate | Docs 41, 52, indep eval | Stops overfitting | Low | Preregistered protocol |
| 2 | Per-stage ceiling analysis on that set | §17 | Targets real losses | Low | Stage table |
| 3 | Make numeric-after-refusal and ambiguous/incomplete safe by default | A5–A7, c08/c28 | Removes P0 | Medium | Zero confident-wrong on controls |
| 4 | Replace stale flag comments; collapse flags into named profiles; fix comment/value drift | `config.py` | Maintainability | Low | Unit test asserting defaults |
| 5 | Add authenticated OpenAI-compatible gateway + relax doctor under consent (Mode B) | §15 | On-prem inference | Medium | Contract tests with a fake server; data-flow doc |
| 6 | Unify routing: one router, KIVON router folded into kernel proposals | §12 P1 | Removes duplication | Medium | Route-equivalence tests |
| 7 | Human voice test with current runtime; try content-aware endpointing on recorded audio | OpenSky `speech.js`, RC02 | Real KIVON feel | Low-medium | Recorded-audio A/B, then human |
| 8 | Tauri sidecar + python-build-standalone packaging prototype (Linux first) | §15 | Ordinary-user install | Medium | Clean-VM install test |
| 9 | Windows/macOS IPC abstraction | §15 | Portability | Medium | CI on both |
| 10 | Investigate AT-SPI helper reuse for Linux control | §14 | Real computer control | Security | Fixture gate, zero wrong actions |

## 19. Measurable acceptance criteria

- Independent set, strict: ≥95% on answerable (denominator ≥100, with CI reported); 0 confident-wrong on controls; 0 restricted-document leaks; false-refusal rate reported.
- Citation: ≥ the same bar on *semantic support*, human-verified sample.
- Voice: human mic/speaker test with recorded outcomes; end-of-speech to first action p50/p95 on a fixed protocol.
- Kernel actions: fixture gate with 0 wrong actions and 0 false pauses; no model/timer can approve.
- Install: clean machine, no Rust/Python/Node/Docker, fully offline option.
- Mode B: all prompt/passages egress listed and user-consented; works with authenticated remote endpoint.

---

## 20. Source references

Docket: `backend/src/docket/services/query/service.py:616-820,1158-1230`; `…/query/citations.py:67-114`; `backend/src/docket/core/config.py:56-57,96,187,322-346,356,365,374`; `infra/retrieval/authorization.py`; `services/query/authorization.py`; `infra/inference/gateway.py`; `services/doctor.py:135-144`; `interfaces/mcp.py:25`; `infra/retrieval/evidence_read.py:48`; `app/docketd/src/{main,socket,worker,health,config}.rs`; `app/docketd/src/kernel/{mod,gate,approver}.rs`; `voice-rd/runtime/src/{vad,wake}.rs`; `voice-rd/kivon/router.py`; `voice-rd/INTEGRATION.md`; `docs/research/upgrade/{18,38,41,52}*.md`; `packaging/KNOWN-LIMITATIONS.md`; `/home/pc/docket-indep-eval/REPORT.md` (outside repo).
OpenSky @ `910c29d`: `app/speech.js`, `app/ai.js`, `app/chat-completions.js`, `app/commands.js:297`, `app/controls/{guard,linux}.js`, `app/on-device.js`, `app/gnome.js`, `package.json`, `SECURITY.md`, `ROADMAP.md`, `AGENTS.md`, `docs/{fast-voice,latency,local,desktop-benchmarks}.md`.

## 21. Unresolved questions and research limitations

**Not done (stated plainly):** no code executed; no tests or benchmarks run; OpenSky history, macOS/Windows controllers, browser module, `main.js` dispatch, `realtime.js`, `codex.js`, `audio.js`/playback, workflows internals were **not traced line by line**; Docket UI, `kivon-ui` Tauri code, the kernel's adapters (Gmail, browser, workspace), ingestion internals and the full table engine were inspected only by structure, config and prior reports; the 43/70 historical figure not located; current GPU/ROCm/Ollama state not checked; external papers cited from knowledge without re-fetching. Kernel/M-series results marked `[NOTE]` come from earlier-session notes and their `research/*/REPORT.md` files were not re-opened.

**Open decisions for you:**
1. Which checkout/branch is canonical, and should the kernel and voice work be tracked there?
2. Is Mode B (remote Ollama with auth) acceptable from a privacy standpoint, given passages leave the machine?
3. Is computer control in scope for Docket's first public release, or document intelligence only?

---

## Appendix A. Final questions answered

- **What have I actually built?** A local document-QA system with strong plumbing (supervised daemon, evidence store, authorization, deterministic table engine) whose default accuracy on unseen documents is roughly 50–60% strict, plus an experimental agent kernel and voice stack that have not been verified by a human.
- **How does Docket work end to end?** §4 and §7.1–7.2.
- **How does OpenSky work end to end?** §6 and §7.3–7.4.
- **What limits Docket's accuracy?** Table-path binding and validation, route selection, unsafe fallback, no first-class ambiguity/conflict outcome, and layout-specific extraction rules (§10).
- **Architectural, not model-related?** A1, A2, A3 (in aggregate), A5, A6, A10.
- **Unnecessarily complex?** Yes in orchestration (three routers), flags (≈54) and repo layout (9 worktrees); not in the daemon/store layers.
- **What has OpenSky engineered better?** Provider flexibility, packaging, cross-platform control, measured voice timing, CI gates, data-flow documentation.
- **What has Docket engineered better?** Pre-access authorization, worker supervision, deterministic answer assembly, scheduling gate, evaluation honesty.
- **Adopt?** Concepts: content-aware endpointing, guard/verify pattern, fixture gates, provider-table + endpoint rules, bundled loopback servers, data-flow doc. **Avoid:** Electron/JS code, full merge.
- **Improve without a rewrite?** Yes.
- **Rust / Python?** Rust: daemon, kernel, voice, shell. Python: parsing, indexing, tables, retrieval, verification.
- **Modularize / consolidate?** Gateway, router, profiles / duplicate routers, stale UI after parity.
- **Local vs on-prem?** Local: documents, index, authorization, audio models. On-prem: generation and embedding (Mode B).
- **Portability strategy?** Tauri + Rust sidecar + python-build-standalone/uv; abstract IPC for Windows; Docker only for Mode C.
- **Highest priority?** §18 items 0–3.
- **Experiments still required?** Per-stage ceiling on an independent set; ambiguity/conflict outcome; claim-support gating; endpointing A/B.
- **End state?** §17.

---

## Appendix B. Diagrams

Diagrams 1–10 describe the **current** state as traced in §4–§7 (components named by role, not file). Diagrams 11 (right half), 12–14 are **proposed**. Dashed boxes are flag-off, experimental or untracked in this checkout.

### B1. Current Docket system architecture
```mermaid
flowchart TB
  UI["egui desktop app"] --> D["docketd daemon<br/>HTTP over private Unix socket"]
  TUI["Tauri KIVON window<br/>(separate branch)"] -.-> D
  VR["Rust voice runtime"] -.-> KG["KIVON gateway (Python)"]
  KG -.-> D
  D --> W["Python worker<br/>supervised, own process group"]
  D -.-> K["Agent kernel<br/>DOCKET_KERNEL=on"]
  W --> Q["Query service"]
  W --> ING["Ingestion pipeline"]
  Q --> IDX[("FTS + vector index")]
  Q --> EV[("Evidence store<br/>content-addressed originals, tables")]
  ING --> IDX
  ING --> EV
  Q --> OL["Ollama<br/>qwen3:14b + embedding"]
  K -.-> OL
  classDef key fill:#ECFDF5,stroke:#16A34A,color:#111827;
  class D,W,Q key;
```

### B2. Current OpenSky system architecture
```mermaid
flowchart TB
  BAR["Bar window (renderer)<br/>20 ms audio blocks, text"] --> MAIN["Electron main process"]
  MAIN --> SP["Speech endpointing"]
  SP --> WH["Local Whisper server<br/>loopback, secret path"]
  MAIN --> CL["Model client<br/>Codex / Gemini Live / OpenAI-compatible / local llama-server"]
  CL --> G["Guard<br/>validate batch, recheck target, approvals"]
  G --> CT["Per-OS controller<br/>AT-SPI / native / portal / xdotool"]
  CT --> OS["Desktop"]
  CT --> SS["Screenshot + control hints"] --> CL
  classDef key fill:#ECFDF5,stroke:#16A34A,color:#111827;
  class G,SP key;
```

### B3. Docket startup lifecycle
```mermaid
sequenceDiagram
  participant App as Desktop app
  participant D as docketd
  participant W as Python worker
  participant O as Ollama
  App->>D: connect or start (private socket dir, stale socket cleanup)
  D->>W: spawn in own process group
  W-->>D: ready (startup timeout 120 s)
  D->>W: ping every 10 s
  D->>O: health refresh every 15 s (via worker)
  Note over D,W: failure: backoff 0.5 s to 10 s, restart
  App->>D: shutdown signal
  D->>W: SIGTERM to group, grace, SIGKILL
```

### B4. Docket document ingestion
```mermaid
flowchart TB
  F["Files and folders<br/>ignore rules, size limits"] --> P["Parse pool<br/>Docling, spreadsheet, CSV, text, mail"]
  P --> T["Table repair, regrid, section recovery"]
  T --> C["Chunker (embedding-token limits)"]
  C --> X1[("Full-text index")]
  C --> X2[("Vector index")]
  T --> S[("Structured evidence<br/>tables, cells, locators")]
  F --> O[("Original bytes, content-addressed")]
  C -.-> KL["Entity graph / document layer<br/>flag off"]
  classDef key fill:#ECFDF5,stroke:#16A34A,color:#111827;
  class T,S key;
```

### B5. Docket question-answering pipeline
```mermaid
flowchart TB
  Q["Question + scope + history"] --> SC["Resolve scope to authorized versions<br/>(empty scope: abstain, no model call)"]
  SC --> R["Unified route heuristics"]
  R -->|table route| PL["LLM writes typed plan"]
  PL --> V["Plan validation"]
  V -->|accepted| EX["Deterministic execution<br/>answer assembled from cells"]
  V -->|refused| FB["Limitation, or fall through"]
  R -->|text route| RT["Hybrid retrieval"]
  FB --> RT
  RT --> GEN["qwen3:14b answer"]
  GEN --> CV["Citation label check"]
  EX --> OUT["Result + citations"]
  CV --> OUT
  classDef key fill:#ECFDF5,stroke:#16A34A,color:#111827;
  class V,FB key;
```
Green boxes mark the measured loss points (§10 A1, A5).

### B6. Docket evidence and citation lifecycle
```mermaid
flowchart LR
  A["Authorized version set<br/>(ContextVar capability)"] --> B["Retrieval and evidence reads<br/>intersected with the set"]
  B --> C["Prompt context with citation labels"]
  C --> D["Model answer"]
  D --> E["Label check: exists in context?"]
  E --> F["Citation grants + evidence inspector"]
  D -.-> G["Support check<br/>claim verification, off"]
  classDef key fill:#ECFDF5,stroke:#16A34A,color:#111827;
  class A key;
```

### B7. Docket KIVON voice pipeline
```mermaid
flowchart TB
  M["Microphone"] --> VAD["Neural VAD + echo cancel"]
  VAD --> ST["Local streaming recognizer"]
  ST --> WK["Wake phrase similarity check"]
  WK --> RK["Risk check: numbers, dates, units, names"]
  RK --> RT["Rule router: control, calc, inventory, weather, web, documents, chat"]
  RT -->|documents| D["docketd ask"]
  RT -->|chat / web| LM["Local model"]
  D --> N["Validated answer, normalized for speech"]
  LM --> N
  N --> TTS["Local TTS"] --> SPK["Speaker, interruptible"]
```

### B8. OpenSky voice pipeline
```mermaid
flowchart TB
  M["Microphone, 20 ms blocks"] --> E["Energy gate, onset after 4 blocks"]
  E --> S["At 6 quiet blocks: speculative Whisper"]
  S --> D{"At 13 quiet blocks (260 ms):<br/>transcript is a whole local command?"}
  D -->|yes| L["Run locally, no model call"]
  D -->|no| W["Wait up to 1.2 s of quiet"]
  W --> MC["Model route: text + screenshot"]
  E -->|speaker resumes| X["Discard transcript"]
  MC --> A["Action batch -> Guard"]
```

### B9. OpenSky computer-control pipeline
```mermaid
flowchart TB
  P["Steps from model or built-in command"] --> V["Validate entire batch first"]
  V --> R["Resolve targets: control map, numbers, hints"]
  R --> H{"Needs human review?<br/>click, type, non-safe key"}
  H -->|yes| AP["Approval: user only, never model or timer"]
  H -->|no| CK
  AP --> CK["Recheck cancel, focus, target after waits"]
  CK --> IN["Send input"]
  IN --> RB["Read back: scroll direction, field change, state flip"]
  RB -->|no visible change| UN["Report uncertain, never auto-retry"]
```

### B10. OpenSky agent execution loop
```mermaid
flowchart TB
  S["Request + screenshot + hints"] --> M["Model call (90 s limit)"]
  M --> T{"Exactly one desktop tool call?"}
  T -->|text only| DONE["Answer, history kept (last 8)"]
  T -->|invalid or duplicate id| ERR["Stop with error"]
  T -->|steps 1..8| G["Guard + act"]
  G --> RES["Result + fresh image"] --> M
  M -.->|round 20| PAUSE["Paused after 20 steps"]
```

### B11. Comparative intelligence and agent architectures
```mermaid
flowchart LR
  subgraph Docket
    direction TB
    d1["Ingest + index + evidence"] --> d2["Route + plan + execute"] --> d3["Cited answer"]
    d4["Kernel: typed proposal, policy, approval"] -.-> d2
  end
  subgraph OpenSky
    direction TB
    o1["Screenshot + hints"] --> o2["Model: desktop steps"] --> o3["Guard + input + readback"]
  end
  d4 <-. "shared idea: model proposes, runtime decides" .-> o3
```

### B12. PROPOSED future Docket architecture
```mermaid
flowchart TB
  UI["One shell UI"] --> API["Typed API: ask, tasks, kernel"]
  VO["Voice runtime"] --> API
  API --> RT["Single router"]
  RT --> ENG["Intelligence engine (Python)<br/>outcome: answer, abstain, ambiguous, conflict"]
  RT --> KER["Agent kernel (Rust)<br/>engine is one tool"]
  ENG --> STORE[("Index + evidence + normalized facts")]
  ENG --> GW["Inference gateway"]
  KER --> GW
  GW --> LOC["Local Ollama"]
  GW --> REM["Authenticated on-prem endpoint"]
  EVAL["Independent evaluator<br/>promotion gate"] -.-> ENG
  classDef key fill:#ECFDF5,stroke:#16A34A,color:#111827;
  class RT,GW,EVAL key;
```

### B13. PROPOSED local and remote inference deployment
```mermaid
flowchart LR
  subgraph "Mode A: local"
    A1["Desktop + engine + store"] --> A2["Local model server"]
  end
  subgraph "Mode B: hybrid"
    B1["Desktop + engine + store"] -->|"TLS + token, passages leave machine"| B2["On-prem model server"]
  end
  subgraph "Mode C: central"
    C1["Thin desktop"] -->|"TLS + user auth"| C2["Engine + store + model server"]
  end
```

### B14. PROPOSED security and permission boundaries
```mermaid
flowchart TB
  UNT["Untrusted: documents, web pages, mail, model output"] --> ENG["Engine: evidence only, never instructions"]
  ENG --> CAP["Authorization capability applied before reads"]
  ENG --> PROP["Typed proposals only"]
  PROP --> POL["Runtime policy + provenance"]
  POL --> APP["Approval in a separate process<br/>user action required"]
  APP --> TOOL["Tools: no shell from model text"]
  TOOL --> AUD[("Audit log")]
  GWY["Inference gateway: keyring token, TLS, no redirects"] -.-> ENG
  classDef key fill:#ECFDF5,stroke:#16A34A,color:#111827;
  class CAP,APP key;
```

---

# Engineering Decision Record 1 (2026-12-21)

Scope: your decisions of 2026-12-21 (no canonical-by-default branch; hybrid inference approved as opt-in; computer control stays in scope with per-subsystem release gates) and the five targeted investigations A–E. Read-only again: no source change, no git write, no model call, no benchmark. This record **corrects** two statements in the report above (marked **Correction**).

Evidence labels as before: `[SRC]` read in source this session, `[GIT]` computed from git this session, `[REC]` read from recorded run artifacts this session, `[NOTE]` earlier-session notes, `[INF]` inference, `[UNV]` not verified.

**Exposure notice.** To classify failures I read the independent evaluator's questions, references and runs (`~/docket-indep-eval/private/*`, `runs/*`). That 30+15 screening set is now **exposed development data** for anyone who sees this record. Do not use it again as a promotion gate or tune against it. The unrun 100 answerable questions in that evaluator were not opened.

---

## DR-1. Canonical repository recommendation

### 1.1 What the nine worktrees actually are `[GIT]`

All branches that carry the agent/voice/UI work are **one linear chain** on top of `feat/pdf-table-recovery` `d030b20`. `git merge-base` of each equals `d030b20` and each is 0 commits behind:

| Order | Branch (worktree) | Tip | Commits ahead of d030b20 | Adds |
|---|---|---|---|---|
| 0 | `feat/pdf-table-recovery` (**Local_Agent**) | d030b20 | 0 | table-recovery research, docs to 22 tracked |
| 1 | `checkpoint/m1-m8-kernel` (-checkpoint) | c3584e4 | 4 | removal/observe backend; agent kernel `app/docketd/src/kernel`; voice runtime + KIVON gateway; M1–M8 harnesses |
| 2 | `feat/m85-convergence` (-convergence) | 495403d | 7 | shared provider, task status/cancel, coverage notes |
| 3 | `feat/m9-spectra` (-spectra) | 1a953fd | 10 | visual intelligence |
| 4 | `feat/m91-spectra-completion` (-m91) | a858f6d | 12 | native viewer, form, screen-vs-file |
| 5 | `feat/m10-mnemosyne` (-mnemosyne) | b634ec5 | 14 | persistent memory, reminders, watches |
| 6 | `feat/m11-ascension` (-ascension) | 1e99b86 | 18 | frozen M11 candidate, consent fix |
| 7 | `feat/renaissance-tauri` (-renaissance) | **59610c9** | 21 | Tauri/React KIVON window (`app/kivon-ui`), intent fixes, evidence |
| 7′ | `refactor/monorepo-consolidation` (**Docket**) | 59610c9 + uncommitted | same commit; 961 renames, 56 rename+modify, 11 modified, 16 untracked | layout reorganisation only |

Other facts:
- Only the **tip 59610c9 contains everything**; every intermediate worktree is a strict prefix. Removing a *worktree directory* from the chain loses no tracked content as long as the tip branch survives. Removing a *branch ref* without the tip would also lose nothing. This holds only for tracked content.
- **Nothing in the chain is pushed.** `origin/main` is `eb00abc` (2026-11-09); `feat/renaissance-tauri` is 306 commits ahead and 0 behind. `git branch -r --contains feat/pdf-table-recovery` is empty. The whole body of work exists only on this disk. This is the highest-priority risk, higher than any architectural item.
- **Local_Agent's dirty tree is a stale mixture, not a divergent line.** Its 24 modified files: 16 are byte-identical to the renaissance tip, and 8 differ. I hashed every differing file in `app/` and `backend/` against every chain tip: each equals an earlier chain snapshot (`checkpoint` or `m85`…`m10`). **No source file in this checkout is unique.** The untracked `app/docketd/src/kernel/*`, `app/browser/*`, `voice-rd/kivon`, `voice-rd/runtime` are earlier or identical copies of tracked files at the chain tip.
- **What is unique to the Local_Agent checkout (untracked, not in any commit)**: 1,261 files:

| Path | Files | Size | Content |
|---|---|---|---|
| `research/agentic-r2` | 230 | 33 MB | R2 dossier and results |
| `research/semantic-integration-2026-12-17` | 268 | – | frozen-source semantic candidate, replays |
| `voice-rd/results` | 169 | 3.3 MB | voice evaluation results |
| `research/external-tech-eval` | 122 | – | external technology evaluation (its `.venv` is also linked by the Docket worktree) |
| `research/m1…m8` reports | ≈270 | – | per-milestone reports/ledgers (the tip tracks a subset; these differ or are absent) |
| `docs/research/upgrade/23…52` + others | 50 | – | the entire accuracy research record (docs 23–52) |
| `research/screening-2026-12-17-c` | 34 | 0.5 MB | independent-screening candidate artifacts |
| `app/alpha/screenshots` | 9 | – | UI screenshots |
| `research/inference-ledger.jsonl` | 1 | – | generation-budget ledger |
| `#/docket.sqlite3` | 1 | 392 KB | stray directory literally named `#` `[INF]` created by a shell command; unknown content, do not delete without looking |

- **Other unique state outside any branch**: `stash@{0}` "On main: consolidation-2026-12-01-main-uncommitted"; 16 branches with commits not in the chain (largest: `m-b1-safe-routing` +15, `e-a1-retrieval-ladder` +9, `rr-csv-row-evidence` +6, `acc-step3` +4, then `exp/*`, `preserve/*`, `kag-lite-2` at +1…+2); the independent evaluation at `~/docket-indep-eval` (outside git by design).
- **Ignored but irreplaceable**: `Local_Agent/voice-rd/models` (17 GB), `voice-rd/.venv*` (≈7 GB), `backend/.venv`, `research/external-tech-eval/.venv`. Every other worktree, **including the Docket worktree**, reaches them only through symlinks into `Local_Agent` (verified with `readlink`). Removing or moving `Local_Agent` breaks all voice, backend and worker environments everywhere `[GIT/INF]`.

**Correction to §2/§12:** I wrote that the kernel and voice work were "untracked here, committed on other branches". Confirmed, and stronger: the chain tip is a *superset* of everything checked out here. The earlier statement "canonical repo is not determinable" resolves as: **`feat/renaissance-tauri` @ 59610c9 is the most complete tracked implementation**, but it lacks ≈1,261 files of research and the docs 23–52 that exist only as untracked files in Local_Agent.

### 1.2 Authoritative implementation per subsystem `[GIT/SRC]`

| Subsystem | Authoritative location (tip 59610c9) | Older/duplicate copies | Notes |
|---|---|---|---|
| Intelligence engine (Python `backend/src/docket`) | tip; `service.py` identical to Local_Agent dirty copy; flag defaults identical | Local_Agent working tree (same) | The accuracy-sprint code is committed in the chain; docs 23–52 are not |
| Daemon `docketd`, protocol | tip | Local_Agent untracked copies = older | tests at `app/docketd/tests` |
| Agent kernel | tip (`kernel/` 18,358 lines incl. `visual.rs`, `memory_turn.rs`) | Local_Agent copy is the M1–M8 snapshot (no `visual.rs`, memory) | M10/M11 features live only in the tip |
| KIVON gateway and voice runtime | tip `voice-rd/` | Local_Agent copy | Models, venvs are not in git |
| egui desktop | tip `app/docket-app` | dirty copy (older) | still the default UI |
| Tauri/React KIVON window | **only** in `feat/renaissance-tauri` (`app/kivon-ui`) | none | In Docket worktree as `apps/desktop` |
| Monorepo layout | **only** Docket worktree, uncommitted | – | content-neutral renames |
| Accuracy research docs 23–52, semantic candidate, agentic R2 | **only** untracked in Local_Agent | none | not recoverable from git |

### 1.3 Does the Renaissance UI use the latest intelligence and agent code? `[SRC]`
Yes for the agent: `app/kivon-ui` calls `/v1/kernel/turns`, `/v1/kernel/conversations`, `/v1/kernel/actions`, `/v1/kernel/memory`, `/v1/kernel/work`, `/v1/kernel/cancel`, `/v1/documents`, `/v1/evidence/get`, `/v1/status` of `docketd`. It reaches documents only through the kernel's `documents.ask` tool (`kernel/tools.rs:78`), i.e. the same Python worker. It therefore gets the engine's **defaults** at that commit. Nothing special is passed. It does not use the KIVON Python gateway at all (the gateway posts `/v1/ask` directly, `gateway.py:485`), so the Tauri window and the voice runtime take **different** orchestration paths today.

### 1.4 What would be lost if something were removed
- A worktree directory other than `Local_Agent`: only untracked dirs/symlinks (`kivon-ui/node_modules`, `dist`); nothing unique.
- `Local_Agent` directory: the 1,261 untracked files, the model/venv store, the stash (git dir is shared across worktrees; `git worktree` metadata would also change), and the `#` artifact. **Do not touch.**
- `feat/pdf-table-recovery` ref: nothing (prefix of the chain), but it is the baseline for the table-sprint docs.
- Any of the 16 side branches / the stash: unique commits (listed above).

### 1.5 Recommendation
1. **Integration tip = `feat/renaissance-tauri` 59610c9** plus the monorepo layout (after review) as the single mainline. Do not make the dirty `feat/pdf-table-recovery` checkout the mainline.
2. **The Local_Agent folder remains the physical store for models and venvs until they are relocated** (Step 6).

---

## DR-2. Safe consolidation sequence (all additive until Step 7; nothing is run by this record)

| # | Step | Why (observed problem) | Reversible | Needs your OK |
|---|---|---|---|---|
| 0 | `git bundle create` of all refs + `git stash show -p stash@{0} > file` + `tar` of the 1,261 untracked files and `~/docket-indep-eval`, written to a second disk | Whole body of work is unpushed (§1.1) | creates files only | yes (disk target) |
| 1 | Create a **new** worktree from 59610c9 (not the dirty one), branch `archive/untracked-2026-12-21`, copy the unique untracked set into it, commit (docs 23–52 and research reports are text; exclude `#/`, venvs, `.pyc`, 33 MB `agentic-r2` if you want it as LFS or a tarball release instead) | Research record exists nowhere in git | yes (new branch) | commit authorization |
| 2 | Tag the chain tips (`m1-m8`, `m85`, `m9`, `m91`, `m10`, `m11`, `p2a`) | Lightweight tags are additive and make the prefix relationship explicit | yes | tags are additive |
| 3 | Push backup branches to `origin` **under new names** (e.g. `backup/*`), never overwriting `main` | Remote copy; confirm `origin` is private first (the repo contains research data and eval artifacts) | delete remote branch | **yes: outward-facing** |
| 4 | In the Docket worktree verify rename-only: `git diff -M --stat` plus a content-hash comparison old path → new path; then commit on `refactor/monorepo-consolidation` | 56 files are rename+modify, 11 modified, 1 deleted: these hold the actual semantic edits (`ci.yml`, README, Cargo, `.gitignore`) | yes | commit authorization |
| 5 | Run the existing tests **in the Docket worktree** (Rust `cargo test`, backend unit suite) before and after; compare to tip results | Layout moves can break `DOCKET_WORKER_CMD`, relative paths, `app/*.sh` forwarders | – | explicit OK for the full suite (you restricted it earlier) |
| 6 | Relocate `voice-rd/models` and venvs to a data directory (`~/.local/share/docket/…` via an env var), update symlinks | 17 GB single point of failure; the Docket worktree depends on `Local_Agent` paths (§1.1) | symlink swap | yes |
| 7 | Only then retire redundant worktrees (`-checkpoint`, `-convergence`, `-spectra`, `-m91`, `-mnemosyne`, `-ascension`) with `git worktree remove` (clean trees, branches kept) | They are strict prefixes; nothing unique | recreate from tags | yes |
| 8 | Reconcile the 16 side branches and the stash one at a time into `archive/*` branches or document-and-discard decisions | Unmerged unique commits | – | per branch |

Do **not** delete `Local_Agent`, the stash, side branches or `~/docket-indep-eval`.

---

## DR-3. Source-backed orchestration analysis

### 3.1 The three layers and what each actually does `[SRC]`

| | **Python query path** | **KIVON gateway (Python)** | **Rust kernel** |
|---|---|---|---|
| Entry | worker `query.ask` → `QueryService.ask` (`service.py:616`) | `Assistant.decide` (`gateway.py:304`) then route handlers | `/v1/kernel/turns`, `Kernel` in `kernel/mod.rs` |
| Route choice | `HeuristicQueryClassifier` (FAST/AGENT) + `unified.decide` (5 routes: text/identity/structured/table/multi_document) **with no model call** (`unified.py:1-12`) | `route()` rules first; `classify_with_model` LLM only to break ties (`router.py:54,70`); `intent.understand` rules then `from_model` LLM (`intent.py:132,145`) | LLM semantic resolver `cognition.rs` (one JSON "goal" per turn, `cognition.rs:1-12`) then typed proposal against a tool registry (`tools.rs`), `adapter.rs` lists tools |
| Routes/tools | 5 retrieval/table routes | control, calc, inventory, weather, hybrid, web, documents, chat | `documents.ask/list/observe`, `calculator`, `mail.*`, `browser.*`, apps, memory, reminders, visual, workspace |
| Documents | does the work | forwards unchanged to `/v1/ask` | `documents.ask` calls the same worker (`tools.rs:78`) |
| Conversation state | `history` list passed per request (`api.rs:327`, max turns); rewrite via model (`_rewrite_followup`) | JSON files (`kivon/conversations.py`) plus in-memory `State` (`intent.py:61`) and `Working` (`context.py:222`) | JSON per conversation + `journal.jsonl` with rotation (`store.rs:164,366`), actions table, memory |
| Follow-up resolution | `followup_table.analytical_followup/resolve` (semantic flag) + id follow-up | `intent` turn types (correction, cancellation…), `context.py` figure-aware edits | `semantics::leans`, `REFERRING`/`CONTINUING` word lists (`semantics.rs`) |
| Model calls per turn | table question: rewrite (history), plan, generate (≤3) | router/intent LLM (if rules miss) + backend calls + optional chat/web LLM | cognition resolver + (if documents) the worker's calls + composer |
| Permissions | version capability before reads (`authorization.py`) | scope only from launch options; "speech can never widen scope" `[DOC INTEGRATION.md]` | tool permission strings, effect class, approval digest bound to tool+args+precondition (`approval.rs:10`), approver in separate process (`approver.rs:62`) |
| Cancellation | none inside the worker except process kill; ask timeout 300 s in daemon | `cancel` callable passed into LLM calls | two `CancelToken`s per turn: `stop` (explicit) and `model` (also on supersession) (`mod.rs:173-176`); one-generation `Gate` with aging (`gate.rs`) |
| Failure | abstention/limitation `QueryResult` | `withheld()` keeps risky text on screen | `Status` assigned by runtime, never by model |

### 3.2 Overlaps and conflicts
1. **Three follow-up/turn-type resolvers** (`followup_table.py`, `intent.py`+`context.py`, `semantics.rs`+`cognition.rs`). Same linguistic problem (pronouns, corrections, "and for March?") solved with different word lists. `[SRC]`. A question can be re-interpreted more than once before the table planner sees it. A divergence is plausible but I did not demonstrate a concrete conflicting decision on the same utterance; **that test is outstanding (Work Package WP-5)**.
2. **Documents path forks by front-end**: the Tauri window → kernel → `documents.ask`; the voice runtime → KIVON gateway → `/v1/ask`. Both end in the same worker but with different history shapes, different pre-processing, different risk checks (voice has the numeric/negation confirmation; the kernel has its own consent). Parity of engine results for the same text is therefore not guaranteed `[INF]`.
3. **Duplicated state**: three conversation stores (gateway JSON, kernel JSON+journal, per-request `history`), two memories (gateway `Working`, kernel memory). No single owner.
4. **Duplicated model calls**: a document question can cost a kernel resolver call, then rewrite, plan and generate in the worker. `Gate` serialises only generations the **kernel** requests `[INF]`: the Python gateway and the worker call Ollama directly, so the "one generation at a time" guarantee does not cover them. Contention on one qwen3:14b is not arbitrated end to end. I did not verify gateway/worker bypass at runtime.
5. **Permission boundaries differ in kind**: engine = data-scope capability; kernel = action approval with digest and separate process; KIVON gateway = mode (private/connected/hybrid) and outbound log (`kivon.toml`, `outbound.jsonl`). They are complementary, not conflicting, but there is **no shared policy object**: a "hybrid" web query is governed in Python while a mail action is governed in Rust.
6. **Cancellation does not propagate end to end**: the kernel can cancel its model call and the daemon can stop the worker (SIGTERM/SIGKILL of the process group), but the Python worker has no cooperative cancellation inside `QueryService` and the gateway's `cancel` only reaches its own LLM calls `[SRC partial; worker internals not traced]`.

### 3.3 Necessary specialization (keep)
- Retrieval/table/verification (Python, heavy ML deps): it needs no agent semantics.
- Typed-proposal, approval, consent, tool sandboxing (Rust kernel): this is the safety kernel.
- Real-time audio loop (Rust voice runtime) and the web/weather/chat conveniences of the gateway.

### 3.4 Decision: unified orchestration contract, specialised engines (not one loop)
Evidence for: three resolvers, two document entry paths, no single history/state owner, no end-to-end cancel. Evidence against a single loop: the engines have different latency classes (hundreds of ms for turn-taking vs tens of seconds for documents), languages and trust levels.

**Proposed boundary (preserves existing interfaces):**
1. **Turn contract** = the kernel's existing `TurnRequest`/`Turn` with a stable `request_id`, `conversation_id`, cancel, status owned by runtime. Treat `/v1/kernel/turns` as *the* conversational entry; the KIVON gateway becomes a client of it (voice-specific parts stay: wake, confirmation of risky transcripts, speech normalisation, TTS, web/weather as kernel tools).
2. **Engine contract** = `/v1/ask` (`AskRequest` → `AskResult`), unchanged, extended with a typed `outcome` (answer/abstain/ambiguous/conflict) and a cooperative cancel token to the worker.
3. **One conversation store** (kernel's), with the engine receiving `history` derived from it; the gateway's `conversations.py` migrated, not rewritten.
4. **One gate**: the kernel `Gate` also governs worker generations (the daemon already brokers worker calls).
5. **One policy surface**: connected/hybrid web modes become kernel permissions.
Existing interfaces kept: `/v1/ask`, `/v1/kernel/*`, `/v1/documents`, `/v1/evidence/get`, worker protocol, egui client.

---

## DR-4. Per-failure accuracy classification

### 4.1 Artifacts located `[REC]`
`~/docket-indep-eval/` (outside git): `REPORT.md`; `runs/{baseline,candidate}_screening.jsonl` (45 rows each: answer, citations, `table_status`, `table_refusal` code/message, warnings, `model_calls`, `call_log` timings); `runs/screening_summary.json` (strict grades per id); `private/questions.json` (130 with references), `rubric.json`, `grades_screening.py`, `FROZEN_MANIFEST.json`; libraries `lib-baseline|candidate|master`. Retrieval traces (chunks retrieved) are **not recorded** in the run rows, only the answer, the table refusal and timings. That limits classification of text-path failures.

Arms: baseline = defaults; candidate = `table_period_binding`, `planner_typed_schema`, `table_combine` on (the doc 52 candidate).

### 4.2 Aggregate refusal codes (all 45 questions) `[REC]`

| code | baseline | candidate |
|---|---|---|
| `invalid_plan` ("Extra inputs are not permitted") | 8 | **0** |
| `plan_mismatch` ("filter value '…' is not in the question") | 4 | **9** |
| `unsupported` (no op / file type / period order) | 11 | 12 |
| `ambiguous_table` / `ambiguous_row` | 2 | 2 |
| answered by table engine | 4 | 6 |
| no table route (text path) | 16 | 16 |

The candidate **removed one failure layer and exposed the next**: eight schema-format refusals vanished, nine validator refusals appeared. Two of the former became correct answers (a040, a057); the rest moved to the validator.

### 4.3 First causal failure for each unsuccessful answerable question
(13 fail in both arms; baseline also fails a040, a057 which the candidate fixes.) "First cause" is the earliest stage whose output made the correct answer impossible, from the recorded refusal. Confidence: H/M/L.

| Q | Ask (short) | Evidence in record (baseline → candidate) | **First causal failure** | Second | Shared? | Why the candidate did not fix it | Conf |
|---|---|---|---|---|---|---|---|
| a018 | one site, one month (CSV) | text path, 1 generate call, no citations, "I don't know"; the row exists in the CSV | **Retrieval** (row not retrieved) or Query routing (single-row lookup stays on text path) | Evidence completeness | both | none of the three flags touch the text path or retrieval | **L** (no retrieval trace recorded) |
| a019 | argmax capacity factor, Aug 2025 | `plan_mismatch`: filter '2025-08' not in question → same | **Semantic validation** (rejects the correct normalised period 'YYYY-MM') | Query planning | both | period-binding handles month words/fiscal years; cell values stored as ISO strings still fail the lexical grounding check | H |
| a038 | sum site over 2025 | `invalid_plan` → `plan_mismatch` '2025-01' | **Query planning** (enumerates 12 month filters instead of a year range) | Semantic validation | both | format fixed, then validator rejects the monthly values | H |
| a049 | Q1 + Q2 revenue | `invalid_plan` → `unsupported`: "a sum across parts needs the same single month from different tables" | **Query planning / composition** (two-part sum over quarters unsupported) | Deterministic execution | both | `table_combine` only combines same-period parts | M |
| a053 | notice days in two contracts | "no supported table operation" both arms; prose docs | **Query routing** (prose multi-document question sent to table path; `_OPERATION_RE` contains "how many", `unified.py:60-62`) | – | both | no flag changes route choice (the `_EXPLANATION` bypass is under `semantic_recovery_enabled`, off) | M-H |
| a058 | total 2024 revenue | `ambiguous_table` (also the 2023 file) both | **Document selection** (year in the question is not bound to the file/period) | – | both | binding is applied inside a table, not across documents | H |
| a059 | % change 2023→2024 (two files) | `unsupported` → "which figure comes first in time is not established" | **Semantic validation** (period order not derivable across documents although stated) | Query planning | both | new period binding emits this refusal rather than resolving the order | H |
| a072 | % change 2024→2025 (one file) | same pair | **Semantic validation** (same) | – | both | same | H |
| a073 | argmax of monthly sums | `invalid_plan` → `plan_mismatch` '2025-01' | **Query planning** (needs group-by-month then argmax; plan vocabulary lacks it) | Deterministic execution | both | format fixed; operation still absent | M |
| a075 | Q1 vs Q4 admissions diff | baseline partial (both operands correct, no difference) → `plan_mismatch` '1419' | **Entity/measure binding** (model copies a data cell value into a filter) | Semantic validation | both fail strict (candidate regressed partial→refusal) | validator now refuses what baseline would show | H |
| a078 | total direct cost in ¥ millions (PDF) | `invalid_plan` → `plan_mismatch` 'Personnel' | **Entity/measure binding** (row category used as filter value the validator calls ungrounded) | Document extraction (PDF table structure, unverified) | both | same layer shift | M |
| a085 | passengers Europe + Asia-Pac (docx) | `invalid_plan` → `unsupported`: "calculations over tables in this file type are not supported" | **Deterministic execution** (no table calculation over .docx) | Query routing | both | candidate only reaches the capability limit sooner | H |
| a097 | memo total after venue increase (docx) | `unsupported` both (file type) | **Deterministic execution** (.docx) + mixed prose/table | Query routing | both | same | H |

**Tally of first causes (13 shared failures):** Semantic validation 3 (a019, a059, a072), Query planning 3 (a038, a049, a073), Entity/measure binding 2 (a075, a078), Deterministic execution (file type) 2 (a085, a097), Query routing 1 (a053), Document selection 1 (a058), Retrieval/unknown 1 (a018). Document extraction, answer synthesis, citation support and authorization: **zero demonstrable first causes** here; extraction cannot be ruled out for a078/a085/a097 (L). Model reasoning as a *standalone* first cause: zero demonstrable, but see 4.5.

### 4.4 Controls
| Q | Result (B / C) | First causal failure |
|---|---|---|
| c08 "What is the notice period?" (3 docs) | confident wrong / confident wrong | **Other: no ambiguity outcome.** The text path picks one document (Quillon handbook); nothing tells the engine that several documents are valid. `query_ambiguity_enabled=True` exists but did not fire on this question. |
| c12 conflicting headcount | refusal "no supported table operation" / same | **Query routing** (prose conflict routed to table path) then absent conflict surfacing |
| c26 "What was the revenue?" | confident wrong dump / abstain | **Query routing/Evidence completeness** (candidate better; reason not identified) |
| c28 "total for March?" | abstain (invalid plan) / **confident wrong** (250,384 TEU) | **Entity binding** (candidate's period binding fills the unstated entity) = candidate-introduced regression |
| c20, c30 | pass / pass | – |

### 4.5 What this does and does not establish about the model
**Correction to §10 and the executive summary** ("architectural, not model-related" was stated too strongly):
- Established `[REC]`: the failures occur at **plan generation → validation → execution**, and in route choice and document selection. None is attributable to retrieval, citation or authorization with the recorded traces (except a018, unknown). These are stages whose behaviour is set by prompts, schemas, validators and capability limits.
- Established: 8 `invalid_plan` baseline refusals disappear under the typed schema, so that failure class was **format/prompt design**, not capability.
- **Not established:** whether the remaining `plan_mismatch` refusals are the planner model making binding errors (copying cell values `'1419'`, `'Personnel'` into filters) or the validator refusing legitimate plans. Both readings fit the record. a075 and a078 look like model binding errors; a019/a038/a073 ('2025-08', '2025-01') look like validator over-strictness on correct normalised values. The 10/10 oracle-evidence result (doc 38) tests answer generation from **given** evidence, not plan generation, so it says nothing about planner capability. I do not claim the model has no general limitation.
- A cheap separating experiment exists that needs no new design: replay the 13 recorded questions with a hand-written oracle plan (no model; doc 38 did this for 8) to measure validator over-refusal, and run only the plan-generation call on the same 13 with constrained decoding and, separately, a larger/different model. ≈26 planner calls total, **not run; needs your authorization** and must use a *fresh* set for any decision since this one is now exposed.
- 95% remains the requirement. Current best independent figure 17/30 (56.7%).

---

## DR-5. Proposed architectural boundaries (implementation-ready)

| Boundary | Contract | Existing interface kept | Observed problem it addresses |
|---|---|---|---|
| **B1 Turn API** (one entry for voice/UI/CLI) | `/v1/kernel/turns` with `request_id`, `conversation_id`, cancel | `kernel/mod.rs` types; Tauri client unchanged | two front-end paths (§3.2.2) |
| **B2 Engine API** | `/v1/ask` + `outcome ∈ {answer, abstain, ambiguous, conflict}` + typed `alternatives[]` + cancel | `AskRequest/AskResult` | c08, c12, c28 |
| **B3 Plan stage inside the engine** | planner emits a typed plan; **validator split in two**: structural (schema, closed vocabulary from the table) and semantic (grounding), with refusals recorded per stage | `check_plan`, `plan_schema.py` | 8→0 `invalid_plan`, 4→9 `plan_mismatch` |
| **B4 Route stage** | route chosen by evidence of table content in scope, not by words like "how many" | `unified.decide` | a053, c12 |
| **B5 Doc-selection stage** | period/entity in the question bound to document *before* table choice; `ambiguous_table` becomes an `ambiguous` outcome only if binding fails | `explicit_source_resolution`, `routing.py` | a058 |
| **B6 Inference gateway** | `InferenceGateway` Protocol + OpenAI-compatible authenticated implementation; remote is explicit opt-in with a consent record naming what leaves the machine | `gateway.py` Protocol (today only `OllamaGateway`) | your decision 2; `doctor.py:135-144` blocks non-local |
| **B7 One generation gate** | kernel `Gate` also admits worker generations | `gate.rs` | contention (§3.2.4) |
| **B8 Subsystem release gates** | each of {documents, KIVON voice, task automation, computer control} has its own gate file (below) | existing evaluators | your decision 3 |

**Computer-control fact check `[SRC]`:** Docket's kernel has **no OS-level desktop input**. Its "control" is (a) a Playwright browser adapter in a sandbox (`app/browser/worker.py`: "no conversation, no model and no permissions of its own"), (b) two registered native viewers launched in `bwrap` with no network (`kernel/apps.rs:1-25`, `APPS` = viewer, table), (c) a synthetic workspace and test applications, (d) vision over its **own** captured page, "the host desktop is never captured" (`kernel/visual.rs:1-5`). A grep for xdotool/AT-SPI/uinput/wtype/enigo across kernel, browser and voice sources found nothing. OpenSky's mechanisms therefore add a *new* capability (arbitrary desktop control), not a replacement; per your decision it is in scope but needs its own, stricter gate and an explicit user-visible consent model.

Per-subsystem **release-readiness gates** (separate, none blocks another):
- **Documents:** ≥95% strict on a fresh independent set (n≥100), 0 confident-wrong on controls, 0 authorization leaks.
- **KIVON voice:** human mic/speaker test; typed-vs-spoken parity ≥ engine parity; interruption and echo pass; first-audio and end-of-speech latency p50/p95 reported.
- **Task automation:** fixture gate with 0 wrong actions, 0 unapproved effects, cancel at every step verified.
- **Computer control:** OpenSky-style gate (0 wrong actions, 0 false pauses) per OS/session type, human-reviewed approval for every effect, no model-derived text to a shell.

---

## DR-6. OpenSky integration candidates (exact references)

OpenSky @ `910c29d`, MIT. Nothing is merged. "Class" uses the earlier scale (2 adapt, 3 reimplement concept, 5 investigate). Docket integration points are in the renaissance tip `[SRC]`.

| # | Mechanism | OpenSky source | What it does | Docket integration point | Class | Dependencies / risk |
|---|---|---|---|---|---|---|
| D1 | **Speech endpointing by transcript content** | `app/speech.js:33-34` (`thinkingBlocks=60`, `onsetBlocks=4`), `:48` `useLocalTranscription(recognize,onPartial,complete)`, `:128` `decide()`, `:139` `end()` | 20 ms blocks; 13 quiet blocks (260 ms) end a *whole local command*, else 1.2 s of quiet | `voice-rd/runtime/src/session.rs` end-of-utterance after `vad.rs` (Silero); `complete` = "is this a local control/calculator intent" from the KIVON rules (`router.py`/`intent.py:rule_intent`) | 3 | none new; uses Docket's neural VAD, not their energy gate; test on recorded audio only |
| D2 | **Early (speculative) recognition** | `speech.js:108` `hear(last)`, `:203` start at `pauseBlocks-7`, ≤2 attempts, ≤150 blocks; discard on resume (`:172-180`) | Starts STT during the pause; result reused if speaker stays silent | Recognizer thread in the voice runtime; abort handle already exists as turn cancel (`session.rs:76`) | 3 | extra STT load on CPU; only for short clips |
| D3 | **Turn-taking / barge-in** | `speech.js:161-210` `push()` talking/onset logic (ignore brief noise mid-pause, give the speaker a full pause near the end) ; Gemini `automaticActivityDetection.silenceDurationMs:260` (`gemini-wire.js:25`) | Noise-tolerant pause logic | Docket already has AEC and interrupt handling (`aec.rs`, `os_aec.rs`); compare its interrupt eval first | 5 | only if Docket's own eval shows false cut-offs |
| D4 | **Action batch validation** | `commands.js:297` `maxSteps=8`, `:419` `validate(steps)`, `:472` `validateModel`; `chat-completions.js:~230-262` (single tool, unique call id, text-as-steps rejected, correction round, 20 rounds, 90 s timeout) | Whole-batch schema check before any input | `kernel/tools.rs:230` `validate(tool,args)` already validates args per tool; add **batch** validation for multi-step proposals and the "reject text that looks like actions" rule to `kernel/interpret.rs`/`adapter.rs` | 3 | none |
| D5 | **Target revalidation** | `controls/guard.js:84` `late=400`, `:110` `keyArea`, `:145` `class Guard`, `:566` `before()`, `:952` `after()`; `main.js:1938` `execute` calling `guard.before` (`:2124`) and `guard.after` (`:2172`) | Recheck cancel, focus, target after every wait and just before input; stale target ⇒ stop | Kernel actions carry a precondition in the approval digest (`approval.rs:10`); extend to *time-of-use* recheck for any future desktop adapter in `execute.rs` | 3 | needs a desktop adapter first |
| D6 | **Action verification** | `guard.js:14-24` messages ("No visible change… Do not repeat"), `:37` `expectedState`, `:952` `after()`; `controls/cost.js` | Readback of scroll, field change, toggle state; never auto-retry | Kernel `reconcile` (`execute.rs:447`) already reconciles outcomes; add *observable-effect* checks per tool class | 3 | per-tool readers |
| D7 | **Accessibility-based targeting (Linux)** | `controls/linux.js:1-80` inline Python AT-SPI/D-Bus + Xlib helper (roles, states, `unobstructed()`, privacy regex `PRIVATE`), `controls/map.js:52` `controlMap`, `:108` `hints`, `:150` `pointTarget`, `:170` `findLabel`; `controls/numbers.js` | Enumerates visible controls with stable ids; numbers them | New isolated helper process "desktop-adapter" speaking a typed JSON-line protocol like `app/browser/worker.py`, called from a new kernel tool class; `bwrap` is **not** applicable (it needs the session bus) so a different isolation is needed | 5 → 2 | python3-dbus/Xlib; Wayland (GNOME portal `gnome.js:93 class Portal` + `gnome-portal.py`, Hyprland `grim`/`wtype` `linux.js:213-290`) separate; **security review required** (§DR-5) |
| D8 | **Model provider management** | `ai.js` (service table, `recognize()` key recognition), `connections.js:62 checkKey`, `:86,144 redirect:"error"`, custom-gateway rules in `SECURITY.md` "Custom gateways" (HTTPS for remote, loopback/private-network exceptions, no creds/query/fragment in URL, key cleared on host change) | Provider registry + hardened endpoint rules | Implement `OpenAICompatibleGateway` behind `InferenceGateway` (`infra/inference/gateway.py:121`); config + keyring; relax `doctor.py:135-144` only when the consent record exists | 3 | the *rules* transfer; code is JS |
| D9 | **Portable runtime distribution** | `app/on-device.js:7-36` pinned Hugging Face revision + per-file SHA-256 + size; `app/whisper.js:34 PackagedServer`, `:78-80` random loopback port + 16-byte secret path; `scripts/llama.js`, `scripts/whisper.js:63-68` digest check; `package.json` electron-builder targets (`dmg`, `nsis`, AppImage) | Bundled model servers on loopback with secret path; checksum-verified downloads | Same pattern for Docket's sidecars (worker, Ollama-optional llama-server), with the Docket launcher; Tauri sidecar rather than electron-builder | 3 | none; updater is Electron-specific (reject) |
| D10 | **Fixture gate, zero wrong actions** | `scripts/desktop-bench.js`, `scripts/desktop-bench-window.js`, `test/desktop-benchmarks.test.js`, `docs/desktop-benchmarks.md` | Score what the test app *received* | Docket's `app/testapps` + kernel `tests/kernel.rs` | 3 | – |

Not candidates: Electron shell, `koffi` bindings, i18n, updater, Tesseract-wasm labelling. No wake-word or TTS exists in OpenSky to borrow.

---

## DR-7. Feature-flag simplification strategy

### 7.1 Inventory `[SRC config.py]`
107 settings; **54 booleans (33 default False, 21 default True)**. Usage counted outside `core/config.py` in `backend/src`, `evals`, `voice-rd/kivon` and in `backend/tests`. 51 distinct `DOCKET_*` variables are also read by Rust/Python outside Settings, including **27 kernel variables** (`DOCKET_KERNEL`, `_ACTIONS`, `_APPROVAL`, `_APPROVER`, `_BROWSER`, `_COGNITION`, `_INTERPRET`, `_MAILBOX`, `_MODEL`, `_VISION`, `_WEB`, `_WORKSPACE`, …).

**Defaults that are production today (True):** `unified_engine_enabled`, `table_query_enabled`, `spreadsheet_recovery_enabled`, `explicit_source_resolution`, `adaptive_thinking_enabled`, `structured_evidence`, `table_row_grounding`, `table_row_years_need_table`, `pdf_table_repair`, `pdf_table_caption_context`, `xlsx_period_context_enabled`, `query_scope_enabled`, `query_ambiguity_enabled`, `id_followup`, `answer_think`, `rewrite_enabled`, `deterministic_citations`, `bare_citation_repair`, `reuse_duplicate_content`, `ingest_ignore_enabled`, `legacy_office_enabled`.

### 7.2 Classification

| Class | Flags | Evidence |
|---|---|---|
| **Active production configuration** | the 21 above | default True |
| **Safety controls** (must not be removed or defaulted off) | `query_scope_enabled`, `query_ambiguity_enabled`, `deterministic_citations`, `bare_citation_repair`, `table_row_years_need_table`, `ingest_ignore_enabled`; kernel `DOCKET_KERNEL_APPROVAL*`, `DOCKET_KERNEL_APPROVER`; `reference_mode` and `store_page_images` (privacy: copy vs reference, page images) | scope/citation/authorization code paths; approver separation `approver.rs:62` |
| **Experimental accuracy (default off)** | `semantic_recovery_enabled`, `temporal_normalization_enabled`, `physical_units_enabled`, `candidate_engine_enabled`, `table_period_binding`, `table_combine`, `table_recovery`, `table_alternatives`, `table_source_bound`, `table_unit_provenance`, `table_unit_suffixes`, `planner_typed_schema`, `planner_source_grounding`, `planner_repeated_labels`, `heading_single_word_grounding`, `heading_recovery`, `spreadsheet_section_evidence`, `pdf_format_marks`, `answer_source_conflict_note`, `table_heading_body_expansion`, `coverage_guard_enabled`, `claim_verification_shadow`, `claim_verification_semantic`, `compute_stage_enabled`, `documents_build`, `embed_query_instruct`, `rewrite_think` | each referenced mainly from `evals/*` replay harnesses (`oracle_replay.py`, `dqc*`, `qual100`) and one or two sites in `service.py` |
| **Optional product features (default off)** | `visual_index_enabled` (18 refs), `formula_transcription_enabled` (10), `feedback_enabled` (TUI), `pdf_skip_ocr_with_text_layer` | real call sites outside evals |
| **Deprecated/compatibility candidates** | `compute_stage_enabled` (superseded by the table path; referenced by `eval/runner.py`, `manifest.py`), `rewrite_think`, `embed_query_instruct` | `[INF]`; **not removable without usage demonstration** |
| **Duplicate / conflicting configuration** | **comment says "DEFAULT OFF" but value `True`**: `adaptive_thinking_enabled`, `unified_engine_enabled`, `explicit_source_resolution`, `spreadsheet_recovery_enabled` `[SRC :187,:356,:365,:374]`; the E5 and spreadsheet comments describe `Off = unchanged` while the product runs on | stale documentation |
| **Possibly unreachable** | `store_page_images`: **0 source references** outside config (3 tests) `[SRC grep]`: verify it is not read through `getattr` with a computed name before concluding. `deterministic_citations`, `legacy_office_enabled`, `bare_citation_repair`: referenced once or twice and untested (tests=0), not unreachable. Several experimental flags have **tests=0** (`planner_source_grounding`, `table_source_bound`, `table_unit_suffixes`, `table_unit_provenance`, `planner_repeated_labels`, `heading_single_word_grounding`, `candidate_engine_enabled`) | counted |

### 7.3 Valid combinations and inconsistent ones `[SRC]`
There is **no combination validation**: `core/config.py` has no `model_validator`/`field_validator`. Effective dependencies read from `service.py`:
- Table-route flags (`table_recovery`, `table_alternatives`, `table_combine`, `table_source_bound`, `planner_*`, `candidate_engine_enabled`, `table_unit_*`, `temporal_normalization_enabled`, `physical_units_enabled`) have **no effect unless the table route is taken**, i.e. `unified_engine_enabled` (route TABLE) or `table_query_enabled` (`ask()` `table_on`).
- `spreadsheet_recovery_enabled` is documented as effective only with `unified_engine_enabled` + `table_query_enabled` (config comment).
- `claim_verification_semantic` is read only inside the `claim_verification_shadow` branch (`service.py:816,829`): **semantic=True with shadow=False silently does nothing**.
- `coverage_guard_enabled` acts only when `unified_engine_enabled` produced a plan and route ≠ TABLE (`service.py:739`).
- `semantic_recovery_enabled` changes follow-up handling and **forces `table_on`** for analytical follow-ups and ignores `trimmed` history guards (`ask()` ~lines 650-760): with `unified_engine_enabled=False` it still reroutes, producing a different path than the unified one (comment in code: "the same prose boundary when unified routing is disabled").
- `table_period_binding=True` sets `on_delta=None` (no streaming) when the question has years (`ask()`), a user-visible behavioural side effect not tied to table routing.
- `candidate_engine_enabled` replaces plan generation entirely (`_ask_table`), bypassing `planner_*` flags.
Theoretical space 2^33 off-flags; the **meaningful** space is the cross-product of {unified on/off, table_query on/off, semantic_recovery on/off, candidate on/off} × independent leaf flags. The tested combinations are the three recorded configurations (defaults, candidate-C 3-flag, freeze `candidate-freeze-2026-12-17`).

### 7.4 Strategy (no removal without demonstration)
1. **Do not delete any flag now.** First add a *startup report* (log + `doctor`) that prints the effective flag set, the dependency graph above, and warnings for inert or contradictory combinations. Observed problem: stale comments and silent no-ops.
2. Correct the four stale comments to match values (documentation only).
3. Introduce **named profiles** (`default`, `candidate-table-2026-12-17`, `kernel-alpha`, `eval-oracle`) resolved into the existing flags; evaluators and the daemon take a profile name and record the resolved set in every result (they already record `manifest.py`). This reproduces results without changing behaviour.
4. After the independent evaluator gates a candidate: **promote** the winning flags into code defaults (not new flags) and **retire** a flag only when (a) a repo-wide usage list shows only eval harnesses, (b) its replay results are archived, and (c) it is in no profile. Candidates by evidence: `table_source_bound` (doc planner recovery: no live gain), `planner_repeated_labels`, `heading_single_word_grounding` (replay-only, tests=0).
5. Treat the 27 `DOCKET_KERNEL_*` variables the same way: one `kernel-alpha` profile file (the Docket worktree already has `config/kernel-settings.json`).

---

## DR-8. Prioritized implementation work packages

Each package cites its observed problem. Order is by risk reduction, not effort. None is started.

| WP | Work | Observed problem / source | Acceptance criteria |
|---|---|---|---|
| **WP-0** | Backup and consolidation steps 0–3 of DR-2 | Nothing pushed; 1,261 unique untracked files; models only under Local_Agent (§1.1) | Bundle verifies (`git bundle verify`); restore into an empty dir reproduces tip hash 59610c9; checksum list of the untracked tarball; second-disk copy of `voice-rd/models` verified; remote backup branches exist (if authorized) |
| **WP-1** | Mainline decision and monorepo commit (steps 4–5) | 59610c9 superset; Docket worktree uncommitted | Rename-only check passes (content hashes identical for 961 renames); backend unit suite and `cargo test` results equal to tip's recorded baseline; forwarding scripts work |
| **WP-2** | **Effective-config report + profiles + comment fixes** (DR-7.4 1–3) | Four stale "DEFAULT OFF" comments; no combination validation; `claim_verification_semantic` inert without shadow | `doctor` prints effective flags and warnings; unit test asserts every default value against a table; every eval result records its profile; no behavioural change (golden results unchanged on the recorded 45) |
| **WP-3** | **Split plan validation into structural vs semantic and record the stage** (B3) | 8→0 `invalid_plan` and 4→9 `plan_mismatch`; a019/a038/a073 refused for ISO values | Oracle-plan replay of the 13 recorded questions shows validator over-refusal count (measured, not assumed); a new typed refusal field carries `stage ∈ {structural, semantic, execution, routing}`; over-refusal on oracle plans = 0 for grounded normalised values; **evaluated only on a fresh set** |
| **WP-4** | **First-class `ambiguous`/`conflict` outcome with alternatives** (B2) and **incomplete-question gate before binding** | c08 confident wrong (both arms), c12 refusal, c28 candidate confident wrong | On a fresh control set: 0 confident-wrong on ambiguous/incomplete/conflict (n≥30); alternatives list cites each source; c28-style question with unstated entity never executes |
| **WP-5** | **Orchestration parity test and single follow-up resolver decision** (DR-3.2.1–2) | Three resolvers; two document paths | Same 40 utterances through (a) kernel turn (b) KIVON gateway (c) direct `/v1/ask`: report agreement; differing outcomes listed with cause; only then choose which resolver survives |
| **WP-6** | **Route by table content and document binding** (B4/B5) | a053, c12 routed by words; a058 file/year not bound | Fresh set: prose multi-document and conflict questions route to text (≥ target agreed in advance); year-named question selects the matching file when exactly one exists; no regression on table questions |
| **WP-7** | **Cooperative cancellation and one generation gate across layers** (B7) | §3.2.4/§3.2.6 | Cancel during a worker generation returns within a stated bound (e.g., ≤2 s) and frees the model; concurrent kernel + gateway + worker requests are serialised (measured queue log); no orphaned worker |
| **WP-8** | **Remote inference, opt-in** (B6; your decision 2) | `gateway.py` Ollama-only; `doctor.py:135-144` | `OpenAICompatibleGateway` passes contract tests against a fake server (auth header, TLS, redirects rejected per D8, timeouts, streaming); consent record names provider URL and that prompts/passages leave the machine; default remains local; embeddings model pinned so the index stays valid; no key in logs; works with the outbound log |
| **WP-9** | **Voice endpointing prototype from D1/D2** | OpenSky `speech.js`; Docket `session.rs`/`vad.rs` | Recorded-audio A/B (no live mic): end-of-speech→first action p50 and false-cut-off rate versus current; no regression in interrupt/echo eval; then a human test |
| **WP-10** | **Desktop-control adapter spike (D5–D7), Linux X11 first** | No OS desktop input exists in the kernel (§DR-5) | Design review of isolation and consent before code; fixture gate with 0 wrong actions and 0 false pauses on a synthetic app; every effect needs user approval; stop at any ambiguity; no model text to a shell |
| **WP-11** | **Planner-capability isolation experiment** (§4.5) | Model-vs-design unresolved within planning | With explicit authorization: constrained-decoding vs current planner vs alternative model on the same plan-generation step, scored by oracle-plan equivalence on a fresh set; report per-class errors; no change to defaults |
| **WP-12** | **Portable packaging prototype** (D9 pattern) | Linux-only dev preview, needs Ollama and models | Clean-VM install without Rust/Python/Node/Docker; pinned digests verified; sidecars on loopback/secret path or Unix socket; offline mode works |

Suggested order: WP-0, WP-1, WP-2 → WP-3, WP-4, WP-6 (accuracy, run together on one fresh evaluation set) → WP-5, WP-7 → WP-8 → WP-9 → WP-10/WP-11 → WP-12.

---

## DR-9. Remaining uncertainties

1. **a018** (single-row lookup, text path): no retrieval trace was recorded, so retrieval vs routing is unresolved.
2. Model-vs-validator share of the 9 `plan_mismatch` refusals (§4.5). The experiment in WP-11 and the oracle replay in WP-3 are required before any claim about the model.
3. Whether extraction contributes to a078/a085/a097 (PDF and .docx tables); stored-table inspection was not done this session.
4. Whether the three routers produce **conflicting decisions** for the same utterance (hypothesised, untested; WP-5).
5. Whether the KIVON gateway and the worker bypass the kernel `Gate` at runtime (inferred from structure, not observed).
6. `store_page_images` reachability (grep shows no non-config reference; dynamic access not excluded).
7. The 8 differing dirty files in Local_Agent were matched to chain snapshots by blob hash, so content equivalence is exact; I did not diff the kernel logic between snapshots for behavioural change.
8. The `#/docket.sqlite3` artifact content and origin.
9. `origin` repository visibility (private/public) was not checked before recommending pushes.
10. Linux AT-SPI/Wayland behaviour of OpenSky's helper on this machine: untested; OpenSky's own Windows Smart App Control and Linux-speech gaps remain.
11. The Docket worktree's 56 rename+modify and 11 modified files were counted but not reviewed.
12. Statements about Gate coverage, cancellation inside the Python worker and gateway/worker model calls are `[INF]`/partial.
