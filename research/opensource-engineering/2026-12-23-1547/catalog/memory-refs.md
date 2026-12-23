# Memory and assistant-state references (source-level)

Date 2026-12-23. Clones: `--depth 1` under `/tmp/claude-1000/s/245365216758/scratchpad/refs/misc/`; read only, nothing run. Evidence: **SC** source-confirmed, **RM** README-only. Docket paths relative to `/home/pc/Desktop/Rajdeep_Dev/Docket`.

## 1. Repositories

| Repo | Commit | HEAD date | Licence | Language | Notes |
|---|---|---|---|---|---|
| getzep/graphiti | 2019b92 | 2026-12-21 | Apache-2.0 (`pyproject.toml`; `Zep-CLA.md` for contributors) | Python >=3.11 | v1.0.1, very active. Backends: Neo4j, FalkorDB, Neptune, a `relate` driver; `ingestion/sqlite_state_store.py` exists but only for ingest bookkeeping. Needs an LLM for extraction, an embedder, a reranker. |
| khoj-ai/khoj | df727c9 | 2026-12-19 | **AGPL-3.0-or-later** (`pyproject.toml`, LICENSE) | Python / Django + Postgres pgvector | Copying code would impose AGPL on Docket. |
| khoj-ai/pipali | 014bd34 | 2026-12-20 | Apache-2.0 | TypeScript on Bun + Tauri, drizzle DB | "Beta"; model access defaults to the Pipali Platform (SSO), other servers via Open Responses API. Sandbox uses `@anthropic-ai/sandbox-runtime`. |

Both khoj repos exist under those names. `git log` depth 1, so commit counts and history were not examined.

## 2. Docket baseline (Mnemosyne)  [SC]
- Store: `crates/docketd/src/kernel/memory.rs`, file-based per owner through `Vault` (encrypted files; "No SQLite is involved", `research/m10-mnemosyne/CORRECTION_AND_DELETION.md`). Also `memory_turn.rs`, `schedule.rs`, `schedule_turn.rs`, `embed.rs`, `provenance.rs`.
- `Record`: `id, owner, category (Episodic/Semantic/Procedural/Preference/Prospective), subject, attribute, value, provenance (UserInstruction, UserConfirmedPreference, VerifiedAppState, AuthorizedDocument, VerifiedTaskResult), source{kind,id,version}, created_ms, observed_ms, expires_ms, confirmed, project, sensitivity, validity (Active/Superseded/Withdrawn/Uncertain/Disputed), supersedes`.
- `Record::current(now)` = Active and confirmed and not expired. Corrections are proposed ("Replace A with B?") and applied only on owner confirmation (`memory_turn.rs`); `forget` removes every version in the supersede chain and dependents (`memory.rs:219-240`).
- Not present: an explicit **valid-time interval** (when the fact was true in the world) distinct from record time, point-in-time queries ("what did I say my address was in March?"), or an episode list on a fact (a fact has one `source`).
- `schedule.rs` (`Job`, `Kind`, `State`, `advance`: "Times missed while nothing was running are skipped, not replayed"; notices with dismiss/snooze; one due time notifies once). Test `a_deadline_reminder_fires_once` is the known failing test in `tests/kernel.rs` (overnight report).

## 3. graphiti temporal fact model  [SC]
- `graphiti_core/edges.py::EntityEdge` fields: `fact` (text), `fact_embedding`, `episodes: list[str]` (provenance: every episode that asserted the fact), **`valid_at`** (when the fact became true; future plans use the episode reference time), **`invalid_at`** (when it stopped being true), **`expired_at`** (transaction time: when the system marked it invalid), `reference_time` (episode timestamp), `attributes`. This is a bi-temporal design: world time (`valid_at`/`invalid_at`) versus system time (`created_at`/`expired_at`).
- `utils/maintenance/edge_operations.py`:
  - `resolve_extracted_edges` (line ~472): for each new fact, retrieve related and existing edges between the same endpoints by search, dedupe (exact normalised match with no model call, else LLM picks duplicates), then LLM lists contradicted candidates, then date logic.
  - `resolve_edge_contradictions` (line ~804): **pure date arithmetic**. Skip a candidate if it ended before the new fact began, or began after the new one ended (non-overlapping). Otherwise if `candidate.valid_at < new.valid_at`: set `candidate.invalid_at = new.valid_at` and `candidate.expired_at = now` (first time only). The contradiction detection is the model's job; the consequences are deterministic.
  - `apply_temporal_invalidation` (line ~771): if the new edge itself already has an end date it is stored as historical (`expired_at=now`); if a later-starting candidate exists, the new edge is the one expired. Candidates sorted by `valid_at`.
  - `_extract_edge_timestamps` (line ~842): LLM extracts valid_at/invalid_at from the episode text relative to `reference_time`.
- Search filters `search/search_filters.py`: `DateFilter` + `ComparisonOperator` over `valid_at/invalid_at/created_at/expired_at` in OR-of-AND lists, so "as of date T" is `valid_at <= T AND (invalid_at is null OR invalid_at > T)`.
- Everything else (entity nodes, community detection, graph DB drivers, Cypher, rerankers, LLM prompts) is graph-store and cloud-LLM machinery.

### Can it be adapted to Docket's own store without a graph DB?  Yes, for the fact model only.
Add to `Record` (serde `default`, so existing vault files still load): `valid_from_ms: Option<u64>`, `valid_to_ms: Option<u64>`, `superseded_at_ms: Option<u64>` (system time of the change, i.e. graphiti's `expired_at`), `sources: Vec<Source>` (graphiti `episodes`; `source` stays as the first). Then:
1. `Memory::mark/save` with `supersedes` also sets old `valid_to_ms = new.valid_from_ms.unwrap_or(observed_ms)` and `superseded_at_ms = now` instead of only flipping `validity` - replicating `resolve_edge_contradictions` date rules (the overlap test is ~10 lines).
2. A new `Memory::as_of(owner, query, t)` using the interval test above; `current()` stays the default.
3. Dedupe by identical `(subject, attribute, normalized value)` merges `sources` rather than creating a duplicate (graphiti's exact-match short-circuit with no model call).
Keep Docket's rule that a model may only **propose**; graphiti lets the LLM invalidate automatically, which conflicts with `Provenance` discipline and the confirmation flow, so **do not** adopt LLM-driven auto-invalidation. Docket already detects conflicts deterministically via `(subject, attribute)` keys; graphiti's open-vocabulary edge text would be a regression in precision.
- Verdict **ADAPT (data model + date rules only), confidence high**; **REJECT graphiti as a dependency** (Python, graph DB, per-episode LLM extraction cost, sends text to LLM/embedder - against local-first and the 0-extra-generations budget). Apache-2.0: concepts and small date-logic can be reimplemented freely; if copied literally keep the notice. Evidence SC.
- Work size: small (one `memory.rs` struct migration with serde defaults, one function, tests incl. restart/forget chain). Not done here (research only, no Docket edits). Suggested acceptance tests: correction yields old record with `valid_to == new.valid_from`; `as_of` returns the old fact for a past time and the new for now; forgetting deletes all versions and all `sources` references (extends existing `a_correction_supersedes_and_forgetting_takes_every_version_after_a_restart`).
- Do not cross-wire: graphiti **community summaries** and **LLM entity resolution** are **REJECT** (non-deterministic, costly).

## 4. pipali  [SC]
- Memory = markdown files with frontmatter under `~/.pipali/memory/`, one fact per file; a catalogue (`<memory_catalogue>`, capped 25,000 bytes) is injected in every prompt; bodies on demand (`src/server/memory/index.ts`, 716 lines).
- Recall (`memory/recall.ts`): a **fast LLM selects up to 5 memories** from catalogue plus message; conservative prompt ("user"/"project" memories are not relevant just because a keyword matches"). Cost: one model call per turn.
- "Dream" (`memory/dream.ts`, 266 lines): a hidden skill run as an automation that dedupes/consolidates memory; gates `DREAM_MIN_HOURS=12`, `DREAM_MIN_CONVERSATIONS=5`, `DREAM_MAX_PER_DAY=2`; failed runs do not count so their window is re-reviewed; automation id derived deterministically (UUIDv5-style from user id) so no duplicates; pausing turns it off.
- Scheduling: `automation/scheduler/cron.ts` (croner), `file-watcher.ts` trigger; execution history, executions with statuses `pending|running|awaiting_confirmation|completed`.
- Security: `security/path-validator.ts`, `url-validator.ts`, `approvers.ts`; `sandbox/*` wraps `@anthropic-ai/sandbox-runtime` (OS sandbox for commands).
- Voice: `voice/index.ts` is a thin client to STT/TTS model APIs on the platform; nothing local to reuse.
- Boundary note: memory has no owner isolation beyond `userId`; no provenance classes; no confirmation requirement on writes (the model writes files). Docket's Mnemosyne is stricter.

Decisions:
| Mechanism | Verdict | Confidence | Why |
|---|---|---|---|
| Dream consolidation gates (time AND count AND daily cap; failed runs do not consume the window; derived id) | ADAPT idea | medium | Useful for a future Docket background "tidy memory" job; must remain propose-only (suggestions queue), no autonomous writes. Docket has no consolidation job today. Costs generations: DEFER implementation until budget allows. |
| LLM memory selector per turn | REJECT | high | Docket recall is deterministic (`recall`, `near` with embeddings, `embed.rs`), no per-turn generation. |
| Catalogue-in-prompt with byte cap | ADAPT idea (cap + on-demand body) | low-medium | Only if Docket injects memory lists into prompts; `preferences()` already bounded. |
| Markdown-file-per-fact store | REJECT | high | Docket has vault-encrypted records with validity, provenance, sensitivity. |
| Cron + file-watcher triggers | DEFER | medium | `schedule.rs` has time jobs; file/folder trigger is a possible feature, no code to take (TypeScript, croner). |
| sandbox-runtime for shell tools | DEFER | medium | Relevant only if Docket adds shell/command tools; evaluate separately (Anthropic runtime, Apache-2.0 per npm; **licence not verified here**). |
| Whole app as base or dependency | REJECT | high | Bun/TypeScript/Tauri beta, defaults to a hosted model platform, conflicts with Rust-owned runtime. |

## 5. khoj  [SC partial, AGPL]
- `src/khoj/database/models/__init__.py:871 UserMemory`: per-user long-term memory with `embeddings` (pgvector), `raw` text, optional `agent`, `search_model`; `MemoryMode` enum at line 497 (opt-in modes). Automations in `routers/api_automation.py` (crontab-based scheduled queries, results emailed/notified) and `database/adapters`.
- Memory is raw text plus embedding with no validity, supersession, provenance classes or confirmation; weaker than Docket's Mnemosyne. Scheduling is cron over stored queries; Docket's `schedule.rs` (skip missed runs, notify once, snooze) is more careful.
- **Licence AGPL-3.0-or-later: no code may be copied into Apache-2.0 Docket.** Ideas only.
Verdict **REJECT** (confidence high; SC for model, RM-level for broader product claims). Only conceptual point worth noting: an explicit `MemoryMode`-style per-user opt-in; Docket already has `Memory::enabled/set_enabled(owner)`.

## 6. Summary
- Graphiti: **ADAPT** the bi-temporal fact fields plus the deterministic overlap/invalidation rule and multi-episode provenance into `crates/docketd/src/kernel/memory.rs` (additive serde fields, no graph DB). **REJECT** the engine.
- pipali: **ADAPT idea** (dream-job gating, propose-only) -> **DEFER** build; reject its recall selector and file store; sandbox runtime DEFER/verify licence.
- khoj: **REJECT** (AGPL, weaker memory).
Caveats: no graphiti run or benchmark; claims about its retrieval quality are not tested. pipali/khoj were read at shallow depth; Postgres/Django internals of khoj not traced.
