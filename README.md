<div align="center">

# Docket

**Ask your own documents. See where each answer came from. Get a plain "I don't know" when the files don't say.**

Runs on your computer · Local model through Ollama · Linux · Experimental

[What it does](#what-it-does) · [Screens](#screens) · [How it works](#how-it-works) · [Status](#where-the-work-stands) · [Run it](#run-the-application-from-source) · [Reference](#reference)

<img src="docs/images/answer-with-sources.png" alt="The window answering two questions about a lease, each answer with its source file" width="820">

</div>

## What it does

Docket is a local-first, evidence-backed work assistant; its window is called **Kivon**. Point it at your folders, it ingests your documents into a local index, and answers your questions with citations back to the exact source passages. By default everything runs against a local [Ollama](https://ollama.com) model on your own machine, with no API keys. Three optional features reach outside it, each off until you turn it on: internet lookup, read-only Gmail and a model server on another machine ([PRIVACY.md](PRIVACY.md)).

It is experimental: use test data. **Linux only** (developed and checked on Ubuntu 24.04, Intel/AMD 64-bit). There is no download to install yet; you run it from this repository.

| | | |
|---|---|---|
| **Cited answers**<br>Each answer names the file it used. | **Checked figures**<br>Table calculations run in code, on figures that have a source. | **Honest refusals**<br>An answer that fails the checks is not presented as fact. |
| **Approval first**<br>Reminders and memory wait for your yes. | **Local by default**<br>Your files and questions stay on the machine. | **One pipeline**<br>Typed and spoken requests take the same path. |

## Screens

All three are from the real window, on made-up test documents.

<details open>
<summary><b>An answer with its source</b></summary>

<img src="docs/images/answer-with-sources.png" alt="A follow-up question answered with its source file" width="760">

</details>

<details>
<summary><b>Your document library</b></summary>

<img src="docs/images/library.png" alt="Library page listing Markdown, CSV, Excel and PDF test documents" width="760">

</details>

<details>
<summary><b>"What can you do?" answered honestly</b></summary>

<img src="docs/images/capabilities.png" alt="List of available and unavailable capabilities" width="760">

</details>

## How it works

### From a question to an answer

```mermaid
flowchart TD
  A["Your question<br/>typed or spoken"] --> B["Plan<br/>one step or several"]
  B --> C["Search your files<br/>words and meaning together"]
  C --> D["Draft an answer<br/>local model"]
  C --> E["Calculate<br/>tables, in code"]
  D --> F{"Do the sources<br/>support it?"}
  E --> F
  F -->|yes| G["Answer with citations"]
  F -->|no| H["Say so, or quote the passage"]
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
  classDef good fill:#16A34A,color:#fff,stroke:#16A34A
  class A,B,C,D,E,F,H card
  class G good
```

### Who does what when you ask

```mermaid
%%{init: {'themeVariables': {'actorBkg':'#16A34A','actorTextColor':'#ffffff','actorBorder':'#16A34A','activationBkgColor':'#16A34A33','activationBorderColor':'#16A34A'}}}%%
sequenceDiagram
  autonumber
  actor You
  participant W as Window
  participant S as Docket service
  participant L as Library
  participant M as Local model
  You->>W: Ask a question
  W->>S: Send the request
  S->>L: Search your documents
  L-->>S: Matching passages
  S->>M: Question and passages
  M-->>S: Draft answer or table plan
  S->>S: Calculate and check against the sources
  alt Supported
    S-->>W: Answer with citations
  else Not supported
    S-->>W: Say so, or quote the passage
  end
  W-->>You: Show the result
```

### Approving an action

```mermaid
%%{init: {'themeVariables': {'actorBkg':'#16A34A','actorTextColor':'#ffffff','actorBorder':'#16A34A','activationBkgColor':'#16A34A33','activationBorderColor':'#16A34A'}}}%%
sequenceDiagram
  autonumber
  actor You
  participant S as Docket service
  participant R as Reminders
  You->>S: Remind me tomorrow at 9am
  S-->>You: Here is exactly what I will do
  alt You approve
    You->>S: Yes
    S->>R: Save the reminder
    R-->>S: Saved
    S-->>You: Done
  else You decline or it expires
    S-->>You: Nothing changed
  end
```

### Adding a document

```mermaid
flowchart TD
  A["Files and folders"] --> B["Read<br/>text, tables, scans"]
  B --> C["Split by heading"]
  C --> D["Index<br/>word search and meaning search"]
  D --> E["Keep the original as evidence"]
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
  class A,B,C,D,E card
```

### Anything that changes something

```mermaid
flowchart TD
  A["You ask"] --> B["Docket shows exactly what it will do"]
  B --> C{"Your approval"}
  C -->|yes| D["Do it, then check it happened"]
  C -->|no or expired| E["Nothing changes"]
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
  class A,B,C,D,E card
```

## Where the work stands

| Area | State | Notes |
|---|---|---|
| Questions about your documents, with citations | Working | Accuracy of the current setup is being measured |
| Reminders, memory, resuming conversations | Working | Each change needs your approval |
| Web pages you type | Partial | Opt-in (`--pages`); tested on local test pages |
| Voice | Partial | Built; not yet tried with a real microphone |
| Email | Partial | Read and draft, tested with stand-ins; nothing real is sent |
| Controlling an application | Limited | Only on a separate virtual display |
| Easy installer | Not built | Run from source |

**What comes next**

```mermaid
flowchart TD
  A["Measure accuracy on unseen documents"] --> B["Better ranking of search results"]
  B --> C["Stronger table answers"]
  C --> D["One-step installer"]
  classDef now fill:#16A34A,color:#fff,stroke:#16A34A
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
  class A now
  class B,C,D card
```

## Run the application from source

What the machine needs (recommended, not measured minimums): 16 GB of memory or more, a graphics card with 12 GB for comfortable speed, and about 40 GB of free disk for models, the Python environment and the build.

1. System packages (Ubuntu 24.04):
   ```bash
   sudo apt install build-essential curl git python3.12 python3.12-venv bubblewrap \
     libxkbcommon-dev libwayland-dev libx11-dev libgl1-mesa-dev \
     libwebkit2gtk-4.1-dev libgtk-3-dev          # these two only for --ui web
   ```
2. [Rust](https://rustup.rs) and, for `--ui web`, Node 20.19 or 22.12 and later.
3. [Ollama](https://ollama.com), then `ollama pull qwen3.5:9b-q4_K_M` and `ollama pull qwen3-embedding:0.6b` (about 7 GB).
4. From the repository root, once:
   ```bash
   cargo fetch                                        # the launcher builds offline
   cargo fetch --manifest-path desktop/tauri/Cargo.toml
   (cd frontend && npm ci)                            # only for --ui web
   scripts/launch/make-venv.sh --allow-network        # the Python environment, at the versions in the lock file
   ```
5. Start it, and stop it:
   ```bash
   ./docket start --ui web      # library in ~/docket-product; closing the window stops everything
   ./docket stop
   ```

`./docket diagnose` lists what is missing. The first start compiles the program and takes several minutes; `./docket start --no-build` starts what is already built. To protect conversations, memory and reminders add `--encrypt`, then keep a recovery copy of the key with `./docket key export` (documents and their index are not covered: use disk encryption). The rest of the page is about the `docket` command for your own documents.

## Working in this repository

```bash
make doctor                    # what is installed and what is missing
make -j4 test                  # every suite; no model is called
./docket start --ui web --data ~/docket-try   # the product on a scratch library; needs Ollama
./docket stop --data ~/docket-try
```

The current state is experimental and not qualified: reworded answers are often shown as quotations from the source, and voice is off unless enabled. Agent rules are in [AGENTS.md](AGENTS.md).

Start with [docs/architecture/OVERVIEW.md](docs/architecture/OVERVIEW.md) and [docs/development/DEVELOPMENT.md](docs/development/DEVELOPMENT.md).

## Reference

Click a heading to open it.

<details>
<summary><b>Repository map</b></summary>

| Path | What is implemented there |
|---|---|
| `frontend/` | The window's pages: React components, state, styles, the client of the shell |
| `desktop/tauri/`, `desktop/legacy/` | The native window shell (Tauri commands, permissions) and the egui fallback window |
| `agent/daemon/` | `docketd`, the trusted service: orchestration, approvals, memory, scheduling, records, workers |
| `agent/protocol/` | The messages shared by the service and its clients |
| `agent/intelligence/core/` | Rust typed contracts and exact table arithmetic (first migrated piece) |
| `agent/python/` | The Python package `docket`: intelligence, documents, knowledge, inference (see below) |
| `agent/inference/`, `agent/cli/` | Local model server launchers; terminal client of the service |
| `voice/` | Speech recognition and synthesis, turn handling, the KIVON gateway |
| `computer-control/` | Desktop accessibility control; `visual/` is the private display and OCR |
| `browser/` | The sandboxed Obscura browser worker and page extraction |
| `config/`, `scripts/`, `packaging/` | Runtime settings, launchers and QA, release files |
| `tests/`, `evals/`, `research/ledgers/`, `docs/` | Cross-component fixtures and test apps, evaluation, the model-request record, documentation |

Inside `agent/python/src/docket/`:

| Package | What is implemented there |
|---|---|
| `intelligence/` | `query` (question pipeline, planning, answers), `tables` (table plans and execution), `verification`, `analysis`, `agent`, `outcome` |
| `documents/` | `parsing` (Docling, OCR, office formats), `ingestion`, `structure` |
| `knowledge/` | `sources`, `connectors`, `index`, `retrieval`, `evidence`, `documents` (identity, fields) |
| `inference/` | `providers` (model gateway), `models` (inventory and installation) |
| `operations/` | status, doctor, backup, feedback, library cleanup |
| `core/`, `interfaces/`, `prompts/`, `eval/` | settings and database, the CLI, MCP and worker entry points, prompts, evaluation harness |

```mermaid
flowchart TD
  UI["frontend + desktop/tauri"] --> D
  CLI["agent/cli, desktop/legacy"] --> D
  VOICE["voice"] --> D
  D["agent/daemon<br/>trusted service"] --> PY["agent/python<br/>documents, knowledge, intelligence"]
  D --> BR["browser"]
  D --> CC["computer-control"]
  PY --> RC["agent/intelligence/core<br/>Rust execution"]
  PY --> M["local model<br/>Ollama or agent/inference"]
  classDef trusted fill:#16A34A,color:#fff,stroke:#16A34A
  class D trusted
```

</details>

### The `docket` command

<details>
<summary><b>Prerequisites</b></summary>

- **Linux only.** The library lock uses Unix file locking and restore needs Linux atomic directory exchange. Windows and macOS are not supported.
- **Python 3.12** (`python3 --version`); the lock file and the installers are for 3.12
- **[Ollama](https://ollama.com)** installed and running, with both required models pulled:
  ```bash
  ollama pull qwen3.5:9b-q4_K_M
  ollama pull qwen3-embedding:0.6b
  ```
- **[pipx](https://pipx.pypa.io/)**, to install Docket into its own isolated environment:
  ```bash
  # Debian/Ubuntu
  sudo apt install pipx

  # Anything else / no system package available
  python3 -m pip install --user pipx
  ```
  Then run `python3 -m pipx ensurepath` and open a **new terminal** — it doesn't take effect in your current shell. (On Debian/Ubuntu, `pip install --user` is blocked by default for system Python — installing via `apt` avoids that entirely.)

</details>

<details>
<summary><b>Install</b></summary>

Docket is installed from a local checkout of this repository, so you always get exactly the code you have checked out. From the repository root (the folder that contains `agent/` and `Makefile`):

```bash
git checkout rust-app           # the branch with current development; use whichever branch or tag you want to run
pipx install --pip-args="-c $PWD/packaging/requirements-lock.txt" ./agent/python
```

The `-c` option installs the library versions this code was checked with, not whatever is newest.

First install downloads several GB (Docling pulls in PyTorch for document parsing) and can take a few minutes.

If your system's default `python3` is older than 3.12, point pipx at a specific interpreter instead:

```bash
pipx install --python python3.12 --pip-args="-c $PWD/packaging/requirements-lock.txt" ./agent/python
```

There is deliberately no `pipx install git+https://…` command here: a branch published on GitHub can lag behind the work in a local checkout, and installing from a stale ref gives you older code than this document describes.

Docket does not fetch anything from Hugging Face on its own. Chunk sizes use a small tokenizer (`Qwen/Qwen3-Embedding-0.6B`) if it is already on the computer and an estimate otherwise; `HF_HUB_OFFLINE=0` lets it be downloaded, and `DOCKET_EMBED_TOKENIZER=heuristic` always estimates.

</details>

<details>
<summary><b>Verify</b></summary>

```bash
docket --version
```

</details>

<details>
<summary><b>What Docket reads</b></summary>

PDF, Word (`.docx`), Excel (`.xlsx`), PowerPoint (`.pptx`), plain text (`.txt`), Markdown (`.md`), CSV, saved HTML (`.html`, `.htm`) and email snapshots (`.eml`, `.mbox`). Legacy `.doc`, `.xls`, `.xlsm`, `.ppt`, Outlook `.msg`, images and recordings are not supported.

Text and Markdown citations identify lines and headings. CSV keeps cell strings, leading zeros and quoted newlines, with record and column locators. HTML keeps visible text and link text, strips active content and fetches nothing. Spreadsheets retain row headers, fiscal-year labels, units and stated notes.

Email citations identify the message, its stored version and body location. Plain text is preferred over HTML. Attachments are listed but never opened or extracted. Email reads a copied snapshot and never changes a mailbox. The default limit is 64 MiB per file and 1,000 messages: larger files are refused, and message overflow imports the first 1,000 with a **partial mailbox** notice. Original bytes stay unchanged in the evidence store.

</details>

<details>
<summary><b>Asking questions</b></summary>

Start the product with `./docket start`: the desktop window is where you import documents and ask questions, and `./docket chat` is a terminal conversation with the same running service. The `docket` command below maintains a library; it has no interactive mode of its own.

</details>

<details>
<summary><b>One-shot commands</b></summary>

The same functionality is available as individual commands, handy for scripts:

```bash
# Register a folder as a source
docket sources add ~/Documents/my-project

# List registered sources (prints the source id you'll need below)
docket sources list

# Ingest it (parses, chunks, embeds, indexes — incremental on re-runs)
docket ingest <source-id>

# Ask a question, answered with citations back to your documents
docket query "What is the project's main goal?"
```

A few more useful commands:

```bash
docket ingest --all             # ingest every active source
docket ingest --rechunk --dry-run   # list already-ingested files whose chunks are out of date
docket ingest --rechunk         # re-chunk those files (from the stored originals), then see "Upgrading"
docket reindex                  # rebuild the search indexes under the current embedding model
docket watch <source-id>        # re-ingest automatically on file changes (Ctrl+C to stop)
```

By default, Docket stores its local index and data under `~/.local/share/docket`. Override it with the `DOCKET_DATA_DIR` environment variable if you want it somewhere else.

</details>

<details>
<summary><b>How answers behave</b></summary>

- The window reports the current phase while it works. This is progress reporting; answer text is not streamed.
- Every answer cites the passages it used, like `[report.pdf #a1b2c3d4]`. If the evidence doesn't contain the answer, Docket says `I don't know based on the available evidence.` instead of guessing.
- Answer time depends on the local model, question and available resources. Thinking is on by default. `DOCKET_ANSWER_THINK=false` can reduce latency at the cost of correct answers on harder questions.
- Naming a file explicitly, like `in Revenue-FY2024-25.xlsx`, restricts the search to that file. Topical words alone never do.
- If a question doesn't say which fiscal year and several workbooks hold different values, Docket answers for each year (with units and source) and asks which one you meant.
- Arithmetic across many rows (totals, averages, percentage changes) is done by the language model and is the weakest area: check those figures against the cited rows.

</details>

<details>
<summary><b>Upgrading</b></summary>

A newer Docket upgrades its database automatically the first time it opens it, and an older Docket can no longer query or ingest against the upgraded database. Before upgrading, it keeps a checked copy of the database for 14 days in `schema-backups/` inside the library and says where. That copy holds the database only, so **still back up before the first run after an upgrade:**

```bash
docket backup ~/docket-backup-before-upgrade.zip
git pull                         # or check out the branch or tag you want, from the repository root
pipx install --force --pip-args="-c $PWD/packaging/requirements-lock.txt" ./agent/python
```

Files you have already ingested are not re-chunked automatically, so improvements to how documents are split and indexed only reach new or changed files until you apply them:

```bash
docket ingest --all                 # ends with a notice if some files have chunks from an older recipe
docket ingest --rechunk --dry-run   # see which files, changing nothing
docket ingest --rechunk             # re-chunk them; a failed file is marked and retried next run
docket reindex                      # bring the search indexes up to date (also needed after changing the embedding model)
```

Re-chunking works from the stored copy of each original, so a file you have since edited should be ingested normally instead. If you change `DOCKET_EMBED_MODEL`, queries refuse to run until you run `docket reindex`, rather than mixing incompatible vectors.

</details>

<details>
<summary><b>Settings</b></summary>

All settings are environment variables with a `DOCKET_` prefix:

| Variable | Default | Effect |
|---|---|---|
| `DOCKET_DATA_DIR` | `~/.local/share/docket` | where the index and stored originals live |
| `DOCKET_GEN_MODEL` | `qwen3.5:9b-q4_K_M` | Ollama model that writes answers |
| `DOCKET_EMBED_MODEL` | `qwen3-embedding:0.6b` | Ollama embedding model (run `docket reindex` after changing it) |
| `DOCKET_TERMINAL` | auto-detected | terminal emulator used for the separate window |
| `DOCKET_NO_WINDOW` | unset | `1` runs `docket` in the current terminal |
| `DOCKET_ANSWER_THINK` | `true` | `false` trades accuracy for speed |
| `DOCKET_REWRITE_ENABLED` | `true` | rewrite follow-up questions into a standalone search query |
| `DOCKET_QUERY_SCOPE_ENABLED` | `true` | restrict search when a file is named explicitly |
| `DOCKET_QUERY_AMBIGUITY_ENABLED` | `true` | answer for each fiscal year when the question doesn't say which |
| `DOCKET_EMBED_TOKENIZER` | `Qwen/Qwen3-Embedding-0.6B` | `heuristic` skips the tokenizer download |
| `DOCKET_FEEDBACK_ENABLED` | `false` | opt in to private answer ratings and corrections |
| `DOCKET_MAIL_MAX_BYTES` | `67108864` | refuse email files larger than this many bytes |
| `DOCKET_MAIL_MAX_MESSAGES` | `1000` | first-message limit per mailbox, with a partial-import notice |

</details>

<details>
<summary><b>Check your setup</b></summary>

```bash
docket doctor
```

Doctor checks permissions, disk space, installed model names, index compatibility, database revision, terminal/display availability and the writer lock. It lists local Ollama models without loading one. Each failure includes a suggested fix; only blocking problems give a non-zero exit code.

</details>

<details>
<summary><b>Back up and restore</b></summary>

```bash
docket backup /path/outside-library/snapshot.zip
DOCKET_DATA_DIR=/path/to/new-library docket restore /path/outside-library/snapshot.zip
```

Backup includes a consistent SQLite snapshot, search vectors, stored originals and manifests, imported copies, preferences, private feedback, and the service's records (conversations, memory, reminders, tasks and action records; sealed ones stay sealed and need the same key). Logs, models, browser session data, sign-ins and the keyring key are not included. Omit the destination for a dated directory beside the library. Checksums and library checks run before publication. Backups contain private document content; keep them private.

Restore verifies the snapshot before swapping it into place. A non-empty destination is refused unless you add `--force`. The previous library stays as a dated side copy, and a failed post-restore check rolls the swap back. Restart other Docket windows after restoring. Original user documents are never changed.

</details>

<details>
<summary><b>Remove retained library data</b></summary>

Disconnect a folder in the Sources view first. Purge then explains what it will remove and asks for confirmation:

```bash
docket sources purge "Project notes"
docket library clean          # preview only
docket library clean --apply  # apply retention and trash cleanup
```

Purge removes stored passages, versions and index entries, retaining job history. Unshared stored originals enter trash; originals still referenced by another source remain. `--yes` skips the purge confirmation. Cleanup removes expired or pending library data and trash past its grace period. It does not automatically purge every disconnected source. Original user files are never deleted.

</details>

### More

<details>
<summary><b>Use another local AI client</b></summary>

```bash
docket mcp --help
```

`docket mcp` serves read-only MCP over standard input/output; its help includes a client configuration example. It exposes scoped lexical search, verbatim passage reading and active-source listing. It calls no model, starts no ingestion and takes no writer lock. Empty scopes stay empty; revoked evidence disappears. Passage text is marked as untrusted document content. Use a local client if the documents must remain local; Docket cannot control where a client sends returned passages.

</details>

<details>
<summary><b>Private feedback</b></summary>

No current window records feedback (the terminal UI that did was removed). Items saved earlier, in the private `feedback/` folder of the data directory, can still be reviewed and exported.

Review a saved item against its cited evidence, then export a draft:

```bash
docket feedback review ITEM_ID --expected "Checked fact" --span "A verbatim quote of 20 to 60 characters"
docket feedback export --gold-draft --out /path/to/new-private-draft.yaml
```

Only explicitly reviewed captures are exported. The export masks common sensitive patterns and remains **DRAFT**, with `reviewed: false`; unavailable evidence is skipped. Recheck quotes against a sanitized corpus before accepting a case. Pattern masking is not complete anonymisation.

</details>

<details>
<summary><b>Multiple Docket windows</b></summary>

One process at a time may update a data directory. A second writer waits up to five seconds, then identifies the owning process, start time and operation. Questions, evidence views and source listing stay outside the writer lock. A crashed writer releases its OS lock automatically.

</details>

<details>
<summary><b>Measuring accuracy</b></summary>

`docket eval` runs a set of gold questions against a corpus and reports accuracy, retrieval recall and wrongful abstentions. Two public gold sets, a design-document set and a synthetic spreadsheet-heavy set, ship in [`evals/suites/`](evals/suites/README.md), together with the commands and the recorded results.

New question results and eval question records include optional `latency_by_phase` values in seconds: scope resolution, rewrite, search, evidence resolution, prompt assembly, generation and citation validation. Skipped phases are zero; `overhead` accounts for unclassified work, and enabled computation can add `compute`. Query results also expose `latency_s`. Eval total latency includes a little runner overhead. Older run files still load without phase values.

</details>

<details>
<summary><b>Desktop app</b></summary>

Two windows use the same local service (`agent/daemon`): the egui app in [`desktop/legacy/`](desktop/legacy/) (the default) and the experimental Tauri and React window in [`frontend/`](frontend/). Neither is packaged or supported for everyday use yet; the CLI above is the supported way to maintain a library. Start them with `./docket start` or `./docket start --ui web`.

The earlier Tauri + React prototype was moved out of the repository (it remains in Git history) and does not work with the current backend.

</details>

## License

Apache License 2.0 — see [LICENSE](LICENSE).
