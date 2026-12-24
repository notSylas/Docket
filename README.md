# Docket

Docket is a local-first, evidence-backed work assistant. Point it at your folders, it ingests your documents into a local index, and answers your questions with citations back to the exact source passages — no cloud, no API keys, everything runs against a local [Ollama](https://ollama.com) model on your own machine.

## Repository map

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

## Working in this repository

```bash
make doctor                    # what is installed and what is missing
make -j4 test                  # every suite; no model is called
./docket start --ui web --data ~/docket-try   # the product on a scratch library; needs Ollama
./docket stop --data ~/docket-try
```

The current state is experimental and not qualified: reworded answers are often shown as quotations from the source, and voice is off unless enabled. Agent rules are in [AGENTS.md](AGENTS.md).

Start with [docs/architecture/OVERVIEW.md](docs/architecture/OVERVIEW.md) and [docs/development/DEVELOPMENT.md](docs/development/DEVELOPMENT.md). The rest of this page is about the `docket` command for your own documents.

## Prerequisites

- **Linux** is the verified platform for this branch. The library lock uses Unix file locking, and restore requires Linux atomic directory exchange. Windows and macOS are not verified or supported by these new operations.
- **Python 3.12+** (`python3 --version`)
- **[Ollama](https://ollama.com)** installed and running, with both required models pulled:
  ```bash
  ollama pull qwen3:14b
  ollama pull qwen3-embedding:0.6b
  ```
- **[pipx](https://pipx.pypa.io/)**, to install Docket into its own isolated environment:
  ```bash
  # Debian/Ubuntu
  sudo apt install pipx

  # macOS
  brew install pipx

  # Anything else / no system package available
  python3 -m pip install --user pipx
  ```
  Then run `python3 -m pipx ensurepath` and open a **new terminal** — it doesn't take effect in your current shell. (On Debian/Ubuntu, `pip install --user` is blocked by default for system Python — installing via `apt` avoids that entirely.)

## Install

Docket is installed from a local checkout of this repository, so you always get exactly the code you have checked out. From the repository root (the folder that contains `agent/` and `Makefile`):

```bash
git checkout rust-app           # the branch with current development; use whichever branch or tag you want to run
pipx install ./agent/python
```

First install downloads several GB (Docling pulls in PyTorch for document parsing) and can take a few minutes.

If your system's default `python3` is older than 3.12, point pipx at a specific interpreter instead:

```bash
pipx install --python python3.12 ./agent/python
```

There is deliberately no `pipx install git+https://…` command here: a branch published on GitHub can lag behind the work in a local checkout, and installing from a stale ref gives you older code than this document describes.

On first use Docket also downloads a small tokenizer (`Qwen/Qwen3-Embedding-0.6B`) from Hugging Face, used to keep chunks within the embedding model's limits. Offline, it falls back to an estimate and logs a warning; set `DOCKET_EMBED_TOKENIZER=heuristic` to skip the download.

## Verify

```bash
docket --version
```

## What Docket reads

PDF, Word (`.docx`), Excel (`.xlsx`), PowerPoint (`.pptx`), plain text (`.txt`), Markdown (`.md`), CSV, saved HTML (`.html`, `.htm`) and email snapshots (`.eml`, `.mbox`). Legacy `.doc`, `.xls`, `.xlsm`, `.ppt`, Outlook `.msg`, images and recordings are not supported.

Text and Markdown citations identify lines and headings. CSV keeps cell strings, leading zeros and quoted newlines, with record and column locators. HTML keeps visible text and link text, strips active content and fetches nothing. Spreadsheets retain row headers, fiscal-year labels, units and stated notes.

Email citations identify the message, its stored version and body location. Plain text is preferred over HTML. Attachments are listed but never opened or extracted. Email reads a copied snapshot and never changes a mailbox. The default limit is 64 MiB per file and 1,000 messages: larger files are refused, and message overflow imports the first 1,000 with a **partial mailbox** notice. Original bytes stay unchanged in the evidence store.

## Interactive mode

On a Linux desktop, `docket` opens the session in its own terminal window and returns your shell immediately. `docket chat` always runs in the current terminal, and `docket launch` always opens a window (it is what the app-menu icon runs). Over SSH, without a display, or with `DOCKET_NO_WINDOW=1`, `docket` runs in place as before.

- `docket install-launcher` adds a "Docket" entry and icon to your app menu (user files only, under `~/.local/share`); `docket uninstall-launcher` removes them. Docket also offers this once on the first interactive run.
- `DOCKET_TERMINAL` picks the terminal emulator (for example `DOCKET_TERMINAL=kitty`); otherwise `$TERMINAL`, `x-terminal-emulator` and common emulators are tried in turn.
- `DOCKET_NO_WINDOW=1` disables the separate window.

Run `docket` with no arguments in a terminal (or `docket chat`) to open an interactive session. Ask questions back-to-back — follow-ups like "what about X instead?" work because the session remembers recent turns — and manage sources with slash commands:

```
$ docket
docket> /add ~/Documents/my-project
docket> /ingest
docket> What is the project's main goal?
docket> Who is it aimed at?
```

| Command | What it does |
|---|---|
| `/help` | show all commands |
| `/sources` | list registered sources |
| `/add <folder>` | register a folder as a source |
| `/ingest [<source-id>\|all]` | index a source (default: all active) |
| `/mode [auto\|fast\|agent]` | show or set how questions are answered (default: auto) |
| `/clear` | forget the conversation so far |
| `/exit` | leave (Ctrl-D also works) |

## One-shot commands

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

## How answers behave

- The full-screen UI shows **Searching...** immediately, before model work starts, then reports the current phase. This is progress reporting; answer text is not streamed.
- Every answer cites the passages it used, like `[report.pdf #a1b2c3d4]`. If the evidence doesn't contain the answer, Docket says `I don't know based on the available evidence.` instead of guessing.
- Answer time depends on the local model, question and available resources. Thinking is on by default. `DOCKET_ANSWER_THINK=false` can reduce latency at the cost of correct answers on harder questions.
- Naming a file explicitly, like `in Revenue-FY2024-25.xlsx`, restricts the search to that file. Topical words alone never do.
- If a question doesn't say which fiscal year and several workbooks hold different values, Docket answers for each year (with units and source) and asks which one you meant.
- Arithmetic across many rows (totals, averages, percentage changes) is done by the language model and is the weakest area: check those figures against the cited rows.

## Upgrading

A newer Docket upgrades its database automatically the first time it opens it, and an older Docket can no longer query or ingest against the upgraded database. **Back up your data directory before the first run after an upgrade:**

```bash
docket backup ~/docket-backup-before-upgrade.zip
git pull                         # or check out the branch or tag you want, from the repository root
pipx install --force ./agent/python
```

Files you have already ingested are not re-chunked automatically, so improvements to how documents are split and indexed only reach new or changed files until you apply them:

```bash
docket ingest --all                 # ends with a notice if some files have chunks from an older recipe
docket ingest --rechunk --dry-run   # see which files, changing nothing
docket ingest --rechunk             # re-chunk them; a failed file is marked and retried next run
docket reindex                      # bring the search indexes up to date (also needed after changing the embedding model)
```

Re-chunking works from the stored copy of each original, so a file you have since edited should be ingested normally instead. If you change `DOCKET_EMBED_MODEL`, queries refuse to run until you run `docket reindex`, rather than mixing incompatible vectors.

## Settings

All settings are environment variables with a `DOCKET_` prefix:

| Variable | Default | Effect |
|---|---|---|
| `DOCKET_DATA_DIR` | `~/.local/share/docket` | where the index and stored originals live |
| `DOCKET_GEN_MODEL` | `qwen3:14b` | Ollama model that writes answers |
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

## Check your setup

```bash
docket doctor
```

Doctor checks permissions, disk space, installed model names, index compatibility, database revision, terminal/display availability and the writer lock. It lists local Ollama models without loading one. Each failure includes a suggested fix; only blocking problems give a non-zero exit code.

## Back up and restore

```bash
docket backup /path/outside-library/snapshot.zip
DOCKET_DATA_DIR=/path/to/new-library docket restore /path/outside-library/snapshot.zip
```

Backup includes a consistent SQLite snapshot, search vectors, stored originals and manifests, preferences and private feedback. Omit the destination for a dated directory beside the library. Checksums and library checks run before publication. Backups contain private document content; keep them private.

Restore verifies the snapshot before swapping it into place. A non-empty destination is refused unless you add `--force`. The previous library stays as a dated side copy, and a failed post-restore check rolls the swap back. Restart other Docket windows after restoring. Original user documents are never changed.

## Remove retained library data

Disconnect a folder in the Sources view first. Purge then explains what it will remove and asks for confirmation:

```bash
docket sources purge "Project notes"
docket library clean          # preview only
docket library clean --apply  # apply retention and trash cleanup
```

Purge removes stored passages, versions and index entries, retaining job history. Unshared stored originals enter trash; originals still referenced by another source remain. `--yes` skips the purge confirmation. Cleanup removes expired or pending library data and trash past its grace period. It does not automatically purge every disconnected source. Original user files are never deleted.

## Use another local AI client

```bash
docket mcp --help
```

`docket mcp` serves read-only MCP over standard input/output; its help includes a client configuration example. It exposes scoped lexical search, verbatim passage reading and active-source listing. It calls no model, starts no ingestion and takes no writer lock. Empty scopes stay empty; revoked evidence disappears. Passage text is marked as untrusted document content. Use a local client if the documents must remain local; Docket cannot control where a client sends returned passages.

## Private feedback

Enable capture explicitly when starting the full-screen UI:

```bash
DOCKET_FEEDBACK_ENABLED=true docket
```

Press **F9** on an answer to mark it good or not good and optionally enter a one-line correction. The question, answer, cited passage IDs and versions stay in the private `feedback/` folder in the data directory. Feedback is never logged or used for training.

Review a saved item against its cited evidence, then export a draft:

```bash
docket feedback review ITEM_ID --expected "Checked fact" --span "A verbatim quote of 20 to 60 characters"
docket feedback export --gold-draft --out /path/to/new-private-draft.yaml
```

Only explicitly reviewed captures are exported. The export masks common sensitive patterns and remains **DRAFT**, with `reviewed: false`; unavailable evidence is skipped. Recheck quotes against a sanitized corpus before accepting a case. Pattern masking is not complete anonymisation.

## Multiple Docket windows

One process at a time may update a data directory. A second writer waits up to five seconds, then identifies the owning process, start time and operation. The full-screen UI says **Another Docket window is updating the library**. Questions, evidence views and source listing stay outside the writer lock. A crashed writer releases its OS lock automatically.

## Measuring accuracy

`docket eval` runs a set of gold questions against a corpus and reports accuracy, retrieval recall and wrongful abstentions. Two public gold sets, a design-document set and a synthetic spreadsheet-heavy set, ship in [`evals/suites/`](evals/suites/README.md), together with the commands and the recorded results.

New question results and eval question records include optional `latency_by_phase` values in seconds: scope resolution, rewrite, search, evidence resolution, prompt assembly, generation and citation validation. Skipped phases are zero; `overhead` accounts for unclassified work, and enabled computation can add `compute`. Query results also expose `latency_s`. Eval total latency includes a little runner overhead. Older run files still load without phase values.

## Desktop app

Two windows use the same local service (`agent/daemon`): the egui app in [`desktop/legacy/`](desktop/legacy/) (the default) and the experimental Tauri and React window in [`frontend/`](frontend/). Neither is packaged or supported for everyday use yet; the CLI above is the supported way to work with your own documents. Start them with `./docket start --demo` or `./docket start --demo --ui web`.

The earlier Tauri + React prototype was moved out of the repository (it remains in Git history) and does not work with the current backend.

## License

Apache License 2.0 — see [LICENSE](LICENSE).

### Full-screen UI

Bare `docket` opens the full-screen UI in its own window. Set `DOCKET_CLASSIC=1` to open the classic prompt there instead, or run `docket chat` for the classic prompt in the current terminal. `docket ui` runs the full-screen UI in the current terminal.
