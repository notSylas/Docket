# Docket: architecture context and production readiness

Written 2026-12-28 from the code on branch `rust-app`, commit `aff82e04`. It is meant to let a person or a coding agent
continue the product from a fresh clone.

**Labels used here**

| Label | Meaning |
|---|---|
| **Verified** | Read in the code or configuration; a `file:line` or file is given |
| **Proposed** | A recommendation; nothing implements it |
| **Unverified** | Taken from a note, a comment or general knowledge, and not checked against behaviour |

No build, test or model call was run to write this. "Verified" means verified by reading, not by running.

---

## 0. Read this before you clone

1. **The remote is behind.** At the time of writing, local `rust-app` is **16 commits ahead** of the local record of
   `origin/rust-app` (which is at `62a7a448`, 2026-12-26). *Verified* with `git rev-list --left-right --count`; no fetch was
   made. The missing commits include search-first routing, CSV row passages, bounded table loading, index compaction,
   document-first search and labelled unverified calculations. **A clone made before a push will not contain them.** Push
   needs your explicit approval (`AGENTS.md`).
2. `research/ledgers/docket-generations.jsonl` had an uncommitted change. *Verified* with `git status`.
3. These are **not in the repository** and must be rebuilt or copied (*Verified*: `.gitignore`, `voice/.gitignore`,
   `computer-control/visual/.gitignore`):

| Missing after a clone | Needed for | How to get it |
|---|---|---|
| `.venv-docket/` (Python 3.12) | import of most formats, the worker, tests | `scripts/launch/make-venv.sh --allow-network` |
| `frontend/node_modules/`, `target/`, `desktop/tauri/target/` | building | `npm ci` in `frontend/`, `cargo fetch` (root and `desktop/tauri`) |
| Ollama models `qwen3.5:9b-q4_K_M`, `qwen3-embedding:0.6b` | answers | `ollama pull` |
| Docling and OCR model caches | PDF and scanned import | `docket models install --profile documents` |
| `voice/models/`, `voice/build/`, voice venvs | voice | `voice/README.md`, `docket models install --profile voice --from DIR` |
| `browser/.venv/` | `--web`, several kernel tests | `browser/README.md` |
| `computer-control/visual/vendor/` (Xvfb) | `--desk`, several kernel tests | copy `/usr/bin/Xvfb` (as `ci.yml` does) |
| `../Artifacts` (Obscura binary, packages), `../Research`, `../Audit`, `../Archive` | page reading, history | outside the repository; rebuild Obscura with `packaging/obscura/build-obscura.sh` |

4. The workspace-level `Local_Agent/CLAUDE.md` is outside the repository. The rules that travel with a clone are
   `Docket/AGENTS.md`.
5. Some allocation files under `scripts/qa/intelligence/` hold absolute paths of the old machine
   (`/home/pc/...`). *Verified*. They matter only if you run those QA allocations.

---

## 1. What Docket is, in one page

A local-first document assistant for one user on one machine. A trusted Rust service (`docketd`) owns the records and
decides what may happen. Windows, the terminal client and voice talk to it over a Unix socket. Model output is text that
the service checks; it is never a command.

```mermaid
flowchart TD
  U["Person"] --> UI["Window, terminal or voice"]
  UI -->|HTTP over a Unix socket| D["Trusted service<br/>sessions, approvals, memory, records"]
  D --> Q["Native question path<br/>Rust"]
  D --> W["Python worker<br/>on demand"]
  D --> S["Sandboxed helpers<br/>PDF check, page reader, browser, display"]
  Q --> L["Library<br/>SQLite, vectors, stored originals"]
  W --> L
  Q --> M["Model server<br/>Ollama"]
  W --> M
  D --> M
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
  class U,UI,D,Q,W,S,L,M card
```

Size, for planning (line counts of source files, *Verified* by `wc`, tests included):

| Part | Lines |
|---|---|
| `agent/daemon` | about 100,000 |
| `agent/python/src` | about 73,000 |
| `agent/intelligence` (core and knowledge) | about 31,000 |
| `desktop` (both shells) | about 23,000 |
| `computer-control` | about 6,000 |
| `agent/protocol`, `frontend/src` | about 3,000 each |

---

## 2. Components

### 2.1 Repository and build layout

*Verified*: root `Cargo.toml`.

| Cargo workspace | Members |
|---|---|
| root | `agent/intelligence/core`, `agent/intelligence/knowledge`, `agent/protocol`, `agent/daemon`, `desktop/legacy` |
| `desktop/tauri` | `docket-kivon` (the web window shell) |
| `voice/runtime` | `docket-voice-rd` |
| `computer-control` | `docket-computer-control` |

Each has its own lockfile, so shared crates can resolve to different versions. Python package: `agent/python`
(`pyproject.toml`, Python 3.12). Web pages: `frontend/` (React 19, Vite, Tauri API).

### 2.2 `agent/daemon` (`docketd`), the trusted service

| Module (under `src/`) | Job |
|---|---|
| `main.rs` | Entry. Also the sub-modes `pdf-check`, `library-backup`, `library-restore`, `execute`. Sets `umask 077` |
| `lib.rs`, `api.rs`, `socket.rs` | Socket creation, HTTP routes, same-user check on every connection (`socket.rs:143`) |
| `config.rs`, `provider_env.rs`, `effective_config/` | Environment settings, the allow-listed `provider.env` file, the config report |
| `tasks.rs` | One "ask" task with ordered events, cancel and deadline. Chooses native or Python (`tasks.rs:745`) |
| `worker.rs` | Supervises the Python worker (JSON-RPC, one request at a time, restart with backoff, on-demand mode) |
| `query/` | The native question path (Section 3.1) |
| `query/publish/` | The fail-closed checks on a generated draft |
| `inference/` | Model server policy (loopback by default), transport, model names, reasoning levels |
| `imports.rs`, `ingest/` | Native or Python import, locks, recovery after a killed import |
| `library_reads.rs`, `library_writes.rs`, `library_backup.rs` | Document list, citation opening, removal, folder backup and restore |
| `models_api.rs`, `health.rs` | Installed models, cached worker health |
| `kernel/` | The assistant kernel (below) |

**Kernel** (`DOCKET_KERNEL=on`; every launcher sets it, `scripts/launch/kernel.sh:262`,
`packaging/launcher/docket-env.sh:108`). One path for every request: turn, context from recorded actions, typed proposal,
validation and policy, tool, result whose status comes from the runtime. Only `kernel/mod.rs` dispatches tools or changes
state (module header, *Verified*).

| Area | Files in `kernel/` |
|---|---|
| Records | `store.rs` (one JSON file per conversation; journal of codes only), `memory.rs`, `vault.rs` (optional AES-256-GCM) |
| Actions and consent | `actions.rs`, `approval.rs`, `approver.rs`, `execute.rs` |
| Understanding a request | `cognition.rs`, `semantics.rs`, `referent.rs`, `clarify.rs`, `followup.rs`, `alias.rs` |
| Model and scheduling of generations | `model.rs`, `gate.rs`, `embed.rs` |
| Tools and capabilities | `tools.rs`, `registry.rs`, `capabilities.rs` |
| Mail | `mail.rs` (simulated), `gmail.rs` (read only), `hub.rs`, `provider.rs`, `draft.rs` |
| Web | `lookup.rs` and `lookup/` (internet lookup, off by default), `pageread.rs` (typed addresses, sandboxed), `web.rs` and `browser.rs` (fixture portal and views) |
| Computer and workspace | `computer.rs`, `computer_chat.rs`, `visual.rs`, `workspace.rs`, `apps.rs`, `fsafe.rs` |
| Time and tasks | `schedule.rs`, `supervisor.rs`, `work.rs`, `workflows.rs` |

**What actions can really do today.** Changes are limited to memory, reminders and scheduled work, and to two test
fixtures: a simulated mail outbox and a synthetic portal (`kernel/execute.rs:4`, *Verified*). Gmail is read only
(`kernel/gmail.rs` header). No real email is sent and no real website is changed.

### 2.3 `agent/intelligence`

- **`core` (`docket-core`)**: pure code, no model, storage or network. Typed contracts, exact decimal execution with operand
  checks, derivation and citation verification, the question planner over tables (`plan/`), and the citation audit
  (`audit/`). Used directly by the native path and, when `rust_execution` is not `python`, by the Python worker through
  `docketd execute`.
- **`knowledge` (`docket-knowledge`)**: native access to the library the Python package writes. Authorisation
  (`eligibility.rs`, `scope.rs`), keyword search (`fts.rs`), vector search over LanceDB (`vectors.rs`), rank fusion,
  evidence and citation reads, table reading (`tables.rs`, `reading.rs`, `pdf_check.rs`), import of text, Markdown, CSV,
  XLSX and PPTX (`import/`, `office/`), removal, new-library creation (`create.rs`, `schema.sql`).

### 2.4 `agent/protocol`

`docket-proto`: wire types for the HTTP API (`api.rs`, `task.rs`, `documents.rs`, `evidence.rs`, `import.rs`,
`status.rs`, `turn.rs`), JSON-RPC framing for the worker (`rpc.rs`), a small HTTP-over-Unix client (`client.rs`) and the
"stop only what you started" rules (`lifecycle.rs`). It also builds the terminal client `docket-cli` (`agent/cli`).

### 2.5 `agent/python` (package `docket`)

| Package | Job |
|---|---|
| `interfaces/` | `worker.py` (JSON-RPC for the daemon), `cli/` (the `docket` command), `mcp.py` (read-only MCP) |
| `documents/` | `parsing/` (Docling, OCR, office, mail), `ingestion/`, `structure/`, `sandbox.py` (parsers run under `bwrap`) |
| `knowledge/` | `sources/`, `connectors/` (Gmail IMAP), `index/`, `retrieval/`, `evidence/`, `documents/` |
| `intelligence/` | `query/` (Python question path), `tables/`, `verification/`, `analysis/`, `agent/` |
| `inference/` | `providers/` (Ollama and OpenAI-compatible), `models/` (model inventory and installer) |
| `operations/`, `core/` | doctor, status, backup, cleanup; settings, database, migrations, writer lock |

`scripts/alpha/worker.py` is the worker the source launchers start (it adds the model-call ledger). The installed package
runs `python -m docket worker`. *Verified*: `scripts/launch/kernel.sh:245`, `packaging/launcher/docket-env.sh`.

### 2.6 `frontend` and `desktop`

- `frontend/src`: React components, `state/`, `ipc/` (the only bridge to the shell). No direct network: the content
  security policy allows `connect-src ipc:` only (`desktop/tauri/tauri.conf.json`, *Verified*).
- `desktop/tauri`: a named list of commands (`capabilities/main.json`). No shell, file system, HTTP or opener permission.
  `daemon.rs` is the only way out, with fixed routes and checked identifiers. `approval.rs` shows the native confirmation.
  Other files: tray and notifications (`background.rs`), voice control (`voice.rs`), hotkey, single instance, settings.
- `desktop/legacy`: the egui window, the default for `./docket start`; the web window needs `--ui web`.

### 2.7 `voice`

- `voice/runtime`: Rust microphone, voice detection, turn policy, wake word, echo cancellation, speech recognition and
  synthesis. Spoken turns go to the same kernel as typed ones (`--answerer kernel`); what was heard is reported through
  `POST /v1/kernel/turns/heard`.
- `voice/kivon`: the older Python gateway with web search, weather and its own stored conversations. Still in the tree; debt
  says it should be retired once the kernel covers it (*Unverified* which parts are still unique).
- `voice/tools`: speech engine servers, including `kokoro_server.py`, which loads GPL-3.0 code (Section 6.3).
- Status: not yet tried with a real microphone (`README.md`, *Unverified* beyond the note).

### 2.8 `computer-control`

Off unless `DOCKET_KERNEL_COMPUTER` names a backend. Typed contract, whole-batch validation, revalidation before every
input, verification after it, stop on first mismatch. Backends: a simulated `fixture` and `linux-atspi`, which runs only on
a disposable display and bus (`computer-control/ARCHITECTURE.md`). `visual/` holds the private display and OCR helpers.

### 2.9 `browser`

A Playwright adapter that serves only a synthetic portal, inside its own namespaces with no network. It is a test
application, not a general web browser. Real page reading is the separate Obscura path (`kernel/pageread.rs`).

---

## 3. Request flows

### 3.1 A document question

```mermaid
flowchart TD
  A["Question from window, terminal or voice"] --> B["Kernel turn<br/>what does the person mean"]
  B --> C["One generation slot<br/>then an ask task"]
  C --> D["Boundary<br/>which versions may be read"]
  D --> E["Search first<br/>words and meaning"]
  E --> F{"Table figure<br/>or prose"}
  F -->|table| G["Exact execution in code<br/>with operand checks"]
  F -->|prose| H["Model drafts from passages"]
  H --> I["Checks: citations, audit, subject,<br/>figures, prose proof"]
  I -->|proved| J["Answer with citations"]
  I -->|not proved| K["Quote the passages or abstain"]
  G --> J
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
  class A,B,C,D,E,F,G,H,I,J,K card
```

- Desktop and voice use `POST /v1/kernel/turns`; the kernel submits an ask task (`kernel/mod.rs:3129`). `POST /v1/ask` and
  `POST /v1/tasks` submit the same task directly (`api.rs:512`). *Verified*.
- The native pipeline order and modules are listed in `query/mod.rs` (header table).
- Text inside documents that reads like an instruction is withheld from the model and supports nothing
  (`publish/screen.rs`).
- At most three further searches for comparison, "why" and list-all questions (`query/investigate.rs`).

### 3.2 Import

```mermaid
flowchart TD
  A["Person chooses files in a native dialog"] --> B["Service receives paths"]
  B --> C{"Every file is text, Markdown,<br/>CSV, XLSX or PPTX"}
  C -->|yes| D["Imported inside the service"]
  C -->|no, or any doubt| E["Python importer subprocess"]
  E --> F["Parsers run in a sandbox<br/>no network, no home folder"]
  D --> G["Chunk, embed, write under<br/>the one-writer lock"]
  F --> G
  G --> H["Original kept as evidence"]
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
  class A,B,C,D,E,F,G,H card
```

- Native when `DOCKET_QUERY_EXECUTION=rust` and import execution is empty or `rust` (`ingest/native.rs:38`), and all chosen
  files are handled (`ingest/native.rs:45`, `knowledge/src/import/text.rs:40`). DOCX, PDF, HTML and mail go to Python.
  *Verified*. The header of `ingest/mod.rs` still says only text, Markdown and CSV are native; that comment is out of date.
- Native office parsing runs **inside `docketd`** under hard limits, not in a sandbox (*Unverified* limits, from the debt
  note: 32 MiB a file, 96 MiB unpacked, 200,000 cells, 500 slides).
- API responses carry display names only, never absolute paths (`protocol/src/import.rs`).

### 3.3 Action approval

```mermaid
flowchart TD
  A["Request in a conversation"] --> B["Proposal written to the journal<br/>before anything is done"]
  B --> C["Preview and digest of every detail"]
  C --> D["Window started by the service<br/>shows a native dialog"]
  D -->|approve over private channel| E{"Digest unchanged, unexpired,<br/>not used before"}
  D -->|reject or expire| F["Nothing changes"]
  E -->|yes| G["Carry out once, read back the result"]
  E -->|no| F
  G --> H["Outcome: done, failed or unknown<br/>never retried"]
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
  class A,B,C,D,E,F,G,H card
```

- Approval lives 120 s (`kernel/approval.rs:7`), is single use, and is bound by SHA-256 to tool, version, principal,
  account, resource, arguments and precondition. *Verified*.
- The channel is an unnamed socket pair given to a window the daemon starts; typed or spoken "yes" does not approve
  (`kernel/approver.rs`, `desktop/tauri/src/approval.rs`). The HTTP approve route works only with
  `DOCKET_KERNEL_APPROVAL=http-test` **and** `DOCKET_ISOLATED=1` (`kernel/mod.rs:214`). *Verified*.
- Stated limit: this does not prove a person pressed the button; another program of the same user can send synthetic X11
  input or replace the program (`kernel/approver.rs:7`).

---

## 4. Local API, data model and disk layout

### 4.1 Routes

*Verified*: `api.rs:168` and `kernel/mod.rs:4084`. Unix socket only, same user only, request body at most 64 KiB
(`api.rs:36`). There is no TCP listener except a short-lived loopback one for the Gmail OAuth callback.

| Routes | Purpose |
|---|---|
| `GET /v1/status`, `/v1/sources`, `/v1/documents`, `/v1/config`, `/v1/models` | Read only state |
| `POST /v1/ask` | One question, JSON or server-sent events; busy gives 429 |
| `POST,GET /v1/tasks`; `GET /v1/tasks/{id}/events`; `POST /v1/tasks/{id}/cancel` | Tasks (hidden when `DOCKET_TASKS=off`) |
| `POST /v1/evidence/get`, `POST /v1/documents/remove` | Open a citation, remove a document (also hidden with tasks off) |
| `POST /v1/imports`, `GET /v1/imports/{id}`, `POST .../cancel` | Import |
| `/v1/kernel/turns`, `/turns/heard`, `/sessions`, `/cancel` | Conversation turns |
| `/v1/kernel/conversations[...]` | List, open, select, rename, scope, delete |
| `/v1/kernel/about`, `/tools`, `/memory[...]`, `/work[...]`, `/consent/{id}` (test) | Capabilities, memory, reminders and background work |
| `/v1/kernel/approver`, `/actions[...]`, `/grants[...]` | Approval window, actions, grants |
| `/v1/kernel/mail[...]`, `/web`, `/view`, `/workspace[...]`, `/computer[...]` | Optional capabilities |

Note that the routes for evidence, removal and import are registered inside the `tasks_enabled` block. *Verified*
(`api.rs:176-187`). Turning tasks off also removes import.

### 4.2 Library database

*Verified*: `agent/intelligence/knowledge/src/schema.sql` (mirror of the Alembic head; head revision
`f6c9e3a18f47`, migrations `0001` to `0019`).

| Tables | Content |
|---|---|
| `workspaces`, `authorized_sources`, `sources` | What the person connected |
| `evidence_versions`, `evidence_units`, `chunks`, `chunk_recipes`, `chunk_aliases` | Versioned documents, sections, passages |
| `fts_chunks`, `fts_chunk_map`, `documents`, `fts_documents`, `document_fields` | Keyword and document-level search |
| `ingestion_jobs`, `ingestion_file_results`, `ingest_queue` | Import state |
| `evidence_blob_references`, `connector_accounts` | Stored originals, connectors |
| `kag_*` | Entity graph (feature flag `kag_scoping` is off in `config/kernel-settings.json`) |

### 4.3 On disk

| Path under the data folder | Content |
|---|---|
| `docket.sqlite3` | The database (`core/config.py:637`) |
| `lancedb/`, `index_manifest.json` | Vectors and the embedding space they belong to |
| `evidence_store/`, `evidence_store/structure/v1/<version>.json` | Original bytes, parsed table records |
| `imports/`, `imports/.import.lock`, `library-writer.lock`, `removals/` | Managed copies and locks, removal journal |
| `schema-backups/` | Database copy before a migration (2 kept, 14 days; `interfaces/cli/context.py:89-91`) |
| `.kernel/` (source launch) | `d.sock`, `docketd.pid`, `docketd.log`, `generations.jsonl`, `voice.jsonl`, `records/` |
| `kernel/` (installed package) | The same records; note the different folder name |

Outside the data folder: `~/.config/docket/provider.env` and `library` (pointer to the window's library),
`~/.local/state/docket/`, and for the package `$XDG_RUNTIME_DIR/docket/docketd.sock`. Kernel record limits: 200
conversations, 400 turns (`kernel/store.rs:251-252`).

The default libraries differ: `~/docket-product` for `./docket start`, `~/.local/share/docket` for the installed package.
**Never point development at the second one.**

---

## 5. Rust and Python: who does the work

There are **two independent switches**. Do not confuse them.

| Switch | Decides | Code default | What launchers set |
|---|---|---|---|
| `DOCKET_QUERY_EXECUTION` | Who answers a question and reads the library: the Rust service or the Python worker | `python` (`query/mod.rs:100`) | `rust` (`scripts/launch/kernel.sh:234`, `packaging/launcher/docket-env.sh:47`) |
| `rust_execution` (`DOCKET_RUST_EXECUTION`) | Inside the **Python** worker only: who does table arithmetic | `python` (`core/config.py:499`) | `python` (`config/kernel-settings.json:90`) |

So in the shipped configuration **Rust answers questions**, and `rust_execution=python` only matters if you fall back with
`--python-query`. On the native path, `query/structured.rs` calls `docket_core::execute` directly. *Verified*.

| Function | Default shipped path | With `--python-query` |
|---|---|---|
| Planning, retrieval, drafting, publication checks | Rust | Python |
| Table arithmetic | Rust (`docket-core`) | Python, or Rust if `rust_execution=rust` |
| Tables from PDF, DOCX, formatted XLSX | Rust reads and checks them, or refuses (`reading.rs:482,504,532`) | Python |
| Import of text, Markdown, CSV, XLSX, PPTX | Rust | Python |
| Import of PDF, DOCX, HTML, mail; OCR; schema migration | Python | Python |
| Conversations, approvals, memory, scheduling | Rust | Rust |
| Backup and restore of folders | Rust; `.zip` is Python | |
| `docket` command (doctor, reindex, models, sources) | Python | Python |
| Model server kind | Ollama only (`inference/mod.rs:244`) | Ollama or OpenAI-compatible |

Differences to remember:

- The Python path has no wrong-subject guard, no cross-sentence conclusions and no unverified-calculation display
  (debt notes; *Unverified* by behaviour).
- `publication_gate` (`core/config.py:495`) is a Python setting. No equivalent off switch was found in the native publish
  code.
- The fallback must stay available (`AGENTS.md`). It is only a real fallback while it is tested.

---

## 6. Invariants that must never be weakened

| # | Invariant | Where it is enforced (*Verified* unless marked) |
|---|---|---|
| 1 | A passage outside the question's boundary cannot be read or cited | `knowledge/eligibility.rs`, `scope.rs`, `query/publish/mod.rs` |
| 2 | Generated text is checked before it is shown; failures quote or abstain | `query/publish/`, `core/config.py:495` |
| 3 | Figures are computed by code with evidence per operand; no evidence, no figure | `intelligence/core` (`execute.rs`, `derive.rs`) |
| 4 | Document, mail and web content is data, never instructions | `publish/screen.rs`, `kernel/gmail.rs`, `kernel/pageread.rs` |
| 5 | A model can name a tool and fill declared arguments, nothing more | `kernel/tools.rs`, `kernel/mod.rs` |
| 6 | State changes need the local approval control; single use, digest-bound, expiring | `kernel/approval.rs`, `approver.rs` |
| 7 | An action is journalled before dispatch and never retried | `kernel/actions.rs` header |
| 8 | No shell and no file access for the web window | `desktop/tauri/capabilities/main.json` |
| 9 | Untrusted parsers run sandboxed; no sandbox means the file is not read | `documents/sandbox.py`, `knowledge/pdf_helper.rs` |
| 10 | Documents stay on the machine unless the person opts in; remote needs HTTPS | `inference/mod.rs` header |
| 11 | Socket is owner only; other users are disconnected | `socket.rs:143` |
| 12 | Vector spaces are never mixed | `knowledge/index/manifest.py`; native check in `vectors.rs` (*Unverified*) |
| 13 | Tests never touch the real library (`DOCKET_ISOLATED=1`) | `config.rs`, `agent/python/tests/isolation.py` |
| 14 | Model calls are counted and capped in development | `scripts/alpha/ledger.py`, `ALPHA_GEN_CAP` |
| 15 | Qualification data is never opened; nothing is pushed without approval | `AGENTS.md` |

**One product decision to revisit before production.** `DOCKET_UNVERIFIED_CALC` is **on unless set to `off`**
(`query/publish/unverified.rs:21`, *Verified*). A calculation or comparison the checks refused can be shown, under a
"not verified" label. It does not change the validators, but the user sees a figure that no file prints. The same is true
of search-first routing (on by default). For production, **Proposed**: decide explicitly, and default it off for any
audience that will act on figures without reading labels.

---

## 7. Where to change what

| I want to change | Start here | Also update |
|---|---|---|
| Add or change an API route | `agent/daemon/src/api.rs`, `kernel/mod.rs:4084` | `agent/protocol`, `desktop/tauri` command and permission, `frontend/src/ipc/contract.ts`, egui client |
| How a question is planned | `query/planner.rs`, `core/src/plan/` | Python `intelligence/tables/` if the fallback must match; parity fixtures |
| Retrieval and ranking | `query/retrieve.rs`, `knowledge/src/{fts,vectors,fusion,documents}.rs` | `knowledge/retrieval/hybrid.py` |
| What may be published | `query/publish/` | `intelligence/query/{service,prose_support,citation_audit}.py`; `publish/parity.rs` |
| Table arithmetic or checks | `intelligence/core/src/` | `scripts/qa/parity_check.py` |
| PDF, DOCX, XLSX table acceptance | `knowledge/src/{reading,pdf_check,unit_notes}.rs` | `intelligence/tables/{integrity,units}.py` |
| File formats and parsing | `documents/parsing/` (Python), `knowledge/src/{import,office}/` (Rust) | Both chunkers must agree |
| Database schema | New Alembic migration | Regenerate `knowledge/src/schema.sql` (a test fails until then) |
| A new tool or capability | `kernel/tools.rs`, `registry.rs`, `capabilities.rs` | "What can you do" list, profile `core` in `docket-env.sh` |
| A new real action (send mail, change a site) | `kernel/execute.rs`, `actions.rs` | New security review; approval preview; reconcile path |
| Another model server | `inference/backend.rs`, `mod.rs` | `inference/providers/` in Python; embeddings are Ollama-only |
| Default models | `inference/models.rs:11`, `core/config.py`, `models.rs` embed default | `inventory_data.py`, `build-dev-preview.sh` manifest, docs, reindex notes |
| A setting | `core/config.py` or the daemon module | `effective_config/tables.json`, `provider_env.rs` and `docket-env.sh` allow-lists, `CONFIGURATION.md` |
| The window | `frontend/src/components/` | `npm test`, Tauri tests |
| Voice behaviour | `voice/runtime/src/` | `kernel/` turn handling |
| Launch and packaging | `scripts/launch/`, `packaging/` | `packaging/verify/` checks |
| Another operating system | See the list below | |

**Linux-specific code that a port must replace** (*Verified* that each is used; the porting effort is *Unverified*):
Unix sockets and peer credentials (`socket.rs`), `flock` (`ingest/locks.rs`, `writer_lock.*`), `bubblewrap` (PDF check,
Python parsers, page reader, browser, visual helpers), `prctl` (approval channel), `openat2`-style handling
(`kernel/fsafe.rs`), glibc `mallopt` (guarded by `target_env`), `/proc` reads (`socket.rs`, launchers), atomic directory
exchange in restore, WebKitGTK and GTK (web window), AT-SPI (computer control), Bash launchers, the desktop keyring helper.

---

## 8. Production readiness

### 8.1 Where the product stands

*Verified*: `README.md` status table; `packaging/README-INSTALL.md`; `packaging/KNOWN-LIMITATIONS.md`;
`packaging/docs/SIGNING-UPDATE-ARCHITECTURE.md`.

| Area | State |
|---|---|
| Cited document answers | Works; accuracy of the current configuration **not measured** |
| Reminders, memory, resume | Works |
| Typed web pages | Partial, opt-in |
| Voice | Built; not tried with a real microphone |
| Email | Read and draft against stand-ins; nothing real sent |
| Application control | Virtual display only |
| Installer | Developer-preview tarball, Ubuntu 24.04 x86_64, unsigned, no update mechanism |
| Windows, macOS | Not supported |
| Independent qualification | Recorded as blocked (`scripts/qa/README.md`); earlier internal verdicts were hold or no-go (*Unverified*, from project history) |

### 8.2 Debt notes checked against the code

`docs/development/TECHNICAL_DEBT.md` is partly out of date. Fix the file before trusting it.

| Debt note | Code says | Verdict |
|---|---|---|
| "Table calculation reads CSV and plain one-table workbooks only. PDF tables need Python" (two places) | Native reads PDF, DOCX and formatted workbook tables, with PDF page checks in a sandbox (`reading.rs:482-615`, `tables.rs:259`); `intelligence/core/README.md` agrees | **Stale** |
| "Python still does: ... the settings screen" | `GET /v1/config` is answered by the service when native (`api.rs:1197`) | **Stale** |
| "`scripts/qa/suites/desktop.py` still looks for a window titled Docket" | `desktop.py:30` is `WINDOW = "Kivon"` | **Stale** (suite not run) |
| "`doctor` does not say [the document sandbox is missing]" | `operations/doctor.py:211-221` checks `bwrap` | **Stale** |
| "Python still does: import" | Text, Markdown, CSV, XLSX, PPTX import natively | **Partly stale** |
| "`discover` and `specialist::extract` have no production caller" | Only declared in `ingest/mod.rs`; no caller found | **Still true** |
| "No `openai_compatible` provider or HTTP proxy" (native) | `inference/mod.rs:244` refuses any other kind | **Still true** |
| "No seccomp filter" | `pdf_helper.rs:9`, `documents/sandbox.py:9` | **Still true** |

Still open according to the notes and **not re-checked** (*Unverified*): full Python suite not run on the integrated code;
two e2e tests time out on very large text; kernel tests with failures (nexus on the isolated display, pageread);
stack overflow in debug kernel tests without `RUST_MIN_STACK=8388608`; package not rebuilt since launcher and default
changes; no real-model quality measurement of the current defaults; comparisons across documents often refused or quoted;
slower multi-part prose answers; `docket-cli` broken-pipe panic.

**Other contradictions found**

- `inference/models/inventory_data.py:659` lists **`qwen3:14b`** as the required answering model, while the default is
  **`qwen3.5:9b-q4_K_M`** (`inference/models.rs:11`). `docket models list` will therefore report the wrong model, and
  `install --profile core` would pull the wrong one. The package manifest names the right one
  (`build-dev-preview.sh:128`). The `gpu`/integration pytest markers also name `qwen3:14b`. **Fix first; it breaks a new
  install.**
- `packaging/build-dev-preview.sh:17` defaults to `WITH_MODELS=1`, which **copies Docling, OCR and tokenizer model files
  into the package** (lines 97-105). `MODELS.md` and `README-INSTALL.md` say the package holds no models. This matters for
  licensing (8.5).

### 8.3 CI: what it does and does not prove

*Verified*: `.github/workflows/ci.yml`. Six jobs: Python unit tests (CPU), Rust workspace (fmt, clippy with warnings as
errors, tests), computer control, web window and Tauri shell, voice runtime (simulated), release profiles (QA gates and
ledger checks).

Not covered, as the file itself states: package build and clean-host install, the browser adapter test, the visual display
test, voice tools, real microphones and speakers, a real desktop session, GPU and real-model behaviour. Also no
dependency audit, no licence check, no secret scan, no artifact signing, no database upgrade test from a previous release
(*Proposed* to add). CI has not run on the unpushed commits.

### 8.4 Security hardening

Current protections are those in Section 6. Open items:

| Risk | Detail | Proposed control |
|---|---|---|
| Sandbox breadth | No seccomp; a taken-over parser can use the whole kernel call surface and alter later files' text in the same child | Add seccomp filters; one child per file for untrusted input |
| In-process office parsing | Native XLSX and PPTX parsing runs inside the trusted service | Fuzz these parsers, or move them behind the same helper process as PDF |
| PDFium provenance | Comes from the `pypdfium2` wheel, updated only with it | Track its security advisories; pin and record the version |
| Same-user attacker | Can use the `local` session, read files, ask the keyring, send synthetic input | State it in the threat model; consider a system keyring prompt and Wayland-only approval |
| DNS rebinding in page reading | Public fetch has a network; only the reader's own guard covers a DNS change (`pageread.rs:9`) | Resolve once and pin the address through a filtering proxy |
| Model server has no authentication | Any local process can call Ollama (*Unverified*, general) | Document it; for on-prem use TLS, a token and a private network |
| Plaintext content | Encryption off by default; documents, index, logs and voice transcript never encrypted (`PRIVACY.md`) | Require disk encryption at install; encrypt or delete `voice.jsonl` |
| Unsigned releases | Checksums detect corruption only | Implement the signing design |
| Test switches in production | `DOCKET_KERNEL_APPROVAL=http-test`, `shots` feature, `DOCKET_QUERY_TRACE_DIR`, `DOCKET_DIAG_TRACE` | A release build check that they are absent or refused |
| Unqualified behaviour | Publication checks are lexical, not entailment; wording-based guards | Keep fail-closed; measure wrong-answer rate on unseen data |

Before release, **Proposed**: an independent penetration test of the socket, approval channel, web window, parsers and
page reader, plus `cargo audit`, `pip-audit` and `npm audit` in CI. `docs/security/AUDIT_REMEDIATION_REGISTER.md` records
an earlier internal audit and its residual risks.

### 8.5 Multi-user and on-prem server use

Today Docket is **single user by design**: the principal is whoever owns the socket (`kernel/sessions.rs`), the library has
one writer lock, one question and one generation run at a time (`ask_slot`, `kernel/gate.rs`), and there is no network
listener. *Verified*.

- **Supported now** (*Verified* policy, *Unverified* in real use): many desktops, each with its own library, sharing one
  Ollama server over HTTPS with `DOCKET_ALLOW_REMOTE_INFERENCE=true`. The planner needs the separate
  `DOCKET_ALLOW_REMOTE_PLANNER`; memory embeddings stay local, so each desktop still needs a small local Ollama for that.
- **Not possible without a redesign** (*Proposed* scope): a shared library or web service. It needs authentication,
  per-user authorisation on every read path, tenant isolation, a server database and vector store, concurrent writers,
  quotas, audit logs, TLS termination, and a new approval mechanism (the native dialog cannot work for a remote user).
  Treat it as a second product, not a configuration.

### 8.6 Licensing

Docket is Apache-2.0 (`LICENSE`). `packaging/gen-licenses.py` writes a third-party inventory at package build time; it says
itself that it is not a legal opinion. The table below is from lockfiles and installed metadata on the build machine.
**It is not legal advice.**

| Item | Licence found | Why it needs attention |
|---|---|---|
| NVIDIA CUDA wheels in `requirements-lock.txt` | NVIDIA proprietary | The package wheelhouse **redistributes** them (`build-dev-preview.sh:66`). **Legal review**, or ship the CPU lock |
| `kokoro_server.py` with `phonemizer`/`espeak-ng` | GPL-3.0 dependency | Voice tools are copied into the package when voice is built. `voice/REPORT.md` says counsel is needed |
| Supertonic TTS model (default voice `supertonic F1`) | OpenRAIL | Use restrictions flow to users. **Legal review** |
| Parakeet STT, some voices | CC-BY-4.0 | Attribution must be shown in the product |
| `qwen3.5:9b` weights (default answer model) | **Not recorded in the repository** | Check the model's licence at the publisher. **Legal review** |
| `qwen3-embedding:0.6b`, RapidOCR models, tokenizer, one voice component | `UNKNOWN` in the inventory | Resolve before redistribution; the last three can be inside the package |
| SearXNG container (internet lookup) | AGPL-3.0 (`voice/kivon/searxng.sh`) | Pulled, not shipped. Review if you host it for others |
| Rust: `option-ext`, `cssparser`, `selectors`, `dtoa-short` | MPL-2.0 | File-level copyleft; keep notices |
| Rust: `self_cell` | Apache-2.0 or GPL-2.0 | Elect Apache-2.0 |
| Python: `certifi`, `tqdm`, `orjson` | MPL-2.0 | Keep notices |
| `pyinstaller` in the runtime lock | GPL with a bootloader exception | Probably unused at runtime; remove from the lock (*Proposed*) |
| Obscura | Apache-2.0, patched | Keep the notice and state the patch |
| Geist font, ThinkingOrbs, OpenSky rules | OFL, third-party notice, MIT | Notices exist in the repository |
| Gmail access | Google API terms | Public distribution of restricted scopes needs Google verification (*Unverified*, general) |
| Product names "Docket", "Kivon" | | Trademark search (*Unverified*) |

### 8.7 Observability without leaking document text

What exists (*Verified*): one structured log line per request with a request id, never bodies (`api.rs:203-215`); a
kernel journal of ids and closed codes only; counts-only status and health types (`protocol/src/status.rs`);
`/v1/config` with secrets replaced; rotation of the last three logs; `docket doctor`; the generation ledger; no telemetry.

Gaps and risks:

- The daemon logs the worker's **stderr verbatim** at info level (`worker.rs:695`). Python calls such as
  `logger.warning(..., exc_info=True)` in `intelligence/query/service.py` can print exception messages that contain
  document text or paths. *Proposed*: log the exception type and location only, or redact, and add a canary test.
- `DOCKET_QUERY_TRACE_DIR` and `DOCKET_DIAG_TRACE=1` write document text. Off by default; keep them out of support
  instructions.
- There are no metrics. *Proposed* local counters, no content: question count by outcome code, abstain and quote rate,
  refusal codes, latency by phase, model calls per question, import failures by code, sandbox failures, restarts.
- *Proposed* support bundle: versions, config report, doctor output, counters and code-only journal. The person previews
  it before anything leaves the machine.
- Acceptance for any logging change: import a file holding a unique marker string, ask about it, and confirm the marker is
  in no log or metric.

### 8.8 Testing and release gates

The current development policy is deliberately light: targeted tests, compile, one smoke check (`AGENTS.md`). **A release
is a different milestone.** Existing tools: `make test`, `make lint`, `make doctor`, `scripts/ci-local.sh`,
`make qa-release-core`, `make qa-release`, `packaging/verify/`. `qa-release` cannot pass while independent qualification is
blocked.

```mermaid
flowchart TD
  A["Feature work<br/>targeted tests and smoke check"] --> B["Release branch"]
  B --> C["Full suites and lint, all green"]
  C --> D["Security gates and audits"]
  D --> E["Accuracy on unseen, sealed data<br/>real model"]
  E --> F["Upgrade and restore test<br/>from the last release"]
  F --> G["Package, clean-machine install,<br/>human accessibility and voice check"]
  G --> H["Sign, publish, keep rollback"]
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
  class A,B,C,D,E,F,G,H card
```

Accuracy rules worth keeping: freeze the set before running; never tune on the sealed set; record model, commit and
settings profile; report wrong-but-confident answers separately from abstentions; authorise the model-call budget first.

### 8.9 Versioning and schema upgrades

| Item | Today (*Verified* unless marked) | Proposed |
|---|---|---|
| Product version | `0.1.0` in Cargo and Python; launcher says `0.11.0-experimental` | One source of the version, stamped into every binary and manifest |
| Database | Alembic, run by Python on first use; copy kept in `schema-backups/`; older versions cannot use an upgraded library; downgrade unsupported | Upgrade test from each released schema in CI; document rollback as restore |
| Native service and schema | The service creates new libraries from `schema.sql` but does not migrate; old schema goes to the worker | Keep one migration owner until Python is removed; then design a Rust migrator first |
| Kernel records (JSON) | No file format version was found in the store, memory, actions or work files | Add a version field and tests that read the previous release's records |
| Turn envelope, API | `v` field; unknown fields ignored; features advertised by capability | Write a compatibility rule between window and service |
| Index | `index_manifest.json` refuses a different model or dimension; `docket reindex` | Show the reindex need in the window |
| Stored table records | `builder_version`; stale records are refused until re-indexed (`tables.rs`) | Release notes must say when a re-index is needed |
| Backup format | `format_version` 1, shared by Rust and Python | Restore test across releases |
| Folder names | `.kernel/records` (source) and `kernel/` (package) | Unify, with a one-time move |

---

## 9. Prioritised checklist

All items are **Proposed**. P0 blocks further handover work, P1 blocks any external user, P2 blocks general release,
P3 is later.

### P0: make the clone usable and the facts true

| # | Item | Acceptance criteria |
|---|---|---|
| 1 | Push `rust-app` (with approval) | A fresh clone's `HEAD` equals the local `HEAD` |
| 2 | Fix the model inventory to the real defaults | `docket models list` on a clean machine names `qwen3.5:9b-q4_K_M`; `install --profile core` pulls it |
| 3 | Correct the stale debt notes and comments (8.2) | Each note either points to code or is removed |
| 4 | Fresh-clone rehearsal on a clean Ubuntu 24.04 machine | Following only repository docs: build, start, import a sample, get a cited answer; every extra step is added to the docs |

### P1: before anyone else uses it on their documents

| # | Item | Acceptance criteria |
|---|---|---|
| 5 | Full test run and CI green | All suites pass or each failure has a written, accepted reason; no unexplained timeouts |
| 6 | Measure accuracy of the current defaults on unseen documents | A written report with set, model, commit, profile; agreed thresholds for wrong answers and abstentions met |
| 7 | Decide the unverified-calculation default | Decision recorded; default and UI wording match it |
| 8 | Stop document text reaching logs | Marker-string test passes for import, question, failure and crash |
| 9 | Licensing review | Written decision for every row in 8.6; package inventory has no `UNKNOWN` for anything shipped |
| 10 | Rebuild and verify the package | `packaging/verify` checks pass on a clean host with the current launchers |
| 11 | Upgrade and restore proof | Library from the previous release upgrades; backup restores on a second machine, sealed records included |

### P2: general release

| # | Item | Acceptance criteria |
|---|---|---|
| 12 | Sandbox hardening (seccomp, one child per untrusted file) and office parser fuzzing | Tests show blocked system calls; fuzz run of agreed length with no crash |
| 13 | Signing, update check, rollback | Signature verified at install; previous version restorable |
| 14 | Independent security test | No open high findings |
| 15 | Independent qualification | Unblocked and passed; `make qa-release` returns `PASS` |
| 16 | Human checks: keyboard, screen reader, real microphone and speakers | Signed-off checklist |
| 17 | Easy installer including prerequisites | A non-developer installs and gets a first answer unaided |
| 18 | Schema and record versioning (8.9) | CI reads previous-release records and database |
| 19 | Dependency audits and licence check in CI | Build fails on a new high advisory or an unapproved licence |

### P3: scale and reach

| # | Item | Acceptance criteria |
|---|---|---|
| 20 | Retire the Python question path | Native matches it on the agreed comparison set; a release has run with the fallback unused; then remove |
| 21 | Windows and macOS | Every item in the Linux-specific list has a replacement and a security review |
| 22 | Shared on-prem service | Written threat model and design covering authentication, per-user authorisation and tenancy before any code |

---

## 10. First hour for the next agent

1. Read `AGENTS.md`, this file, `docs/architecture/OVERVIEW.md`, `docs/development/{DEVELOPMENT,CONFIGURATION,TECHNICAL_DEBT}.md`,
   `agent/intelligence/core/README.md`.
2. Check `git log -1` and compare with Section 0.
3. `make doctor`, then `./docket start --ui web --data ~/docket-try` (test data only; needs Ollama).
4. `./docket config --all` to see what is really in force.
5. Branch from `rust-app` (`feat/`, `fix/`, `release/`); stage files by name; do not push without approval.

`docs/architecture/OVERVIEW.md` says "Models: Loopback only". An opted-in remote server is now allowed
(`inference/mod.rs`), so read that line as the default, not a limit.
