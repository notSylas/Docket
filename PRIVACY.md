# What Docket stores and what leaves your computer

Docket is experimental software. This page describes what the code does today; it is not a contract or terms of service.

## Stored on your computer

| What | Where |
|---|---|
| Copies of the documents you import, their text and search index | the library folder: `~/docket-product` with `./docket start`, `~/.local/share/docket` for the installed package |
| Conversations, saved memory, reminders, tasks, action records | `.kernel/records` or `kernel` inside the library |
| Settings (model server, switches, which library the window used) | `~/.config/docket` |
| Service logs and start-up diagnostics | `.kernel` inside the library, or `~/.local/state/docket` |
| **What you said to the voice companion, as text** (source install) | `.kernel/voice.jsonl` inside the library, plain text, emptied the next time voice starts |
| A copy of the database from before an upgrade | `schema-backups` inside the library, removed after 14 days or when you purge a source |
| **The Gmail sign-in**, once you connect Gmail: the long-lived Google token and the account's address | your desktop keyring (`application=docket`, `purpose=gmail-sign-in`), not a file. It stays until you disconnect in the app or remove your data with `docket-uninstall`. Without a usable keyring it is held in memory only, until Docket closes |
| Backups you make | wherever you put them; they contain your private content |

Nothing is deleted automatically apart from what the table says. Removing documents, purging sources, deleting conversations
and `docket-uninstall --remove-data` are how you remove it.

**Encryption is off by default.** When turned on it covers conversations, memory, reminders, tasks and action records, with a
key kept in your desktop keyring. It does not cover documents, the search index, logs or voice transcripts; use disk
encryption for those.

## What leaves your computer

Nothing, unless you turn on one of these:

| Feature | What is sent | To whom |
|---|---|---|
| Internet lookup (source install only) | the words of your question, and of the previous looked-up question for a follow-up; for weather, a place's coordinates | public search engines through a search service on your machine, MET Norway, and the web pages it reads (they see your network address). Each request is recorded in `voice/data/kivon/outbound.jsonl` |
| A model server on another machine | your questions and the document passages used to answer them | that server |
| Gmail (read only) | your sign-in and searches of your mailbox | Google |
| Downloading models (`docket models install`, `ollama pull`) | ordinary download requests | the model's publisher |

Internet lookup refuses questions that mention your own things ("my", "report", "file" and similar words), but it cannot
recognise every private name. Do not turn it on if a client, person or project name in a question must never be sent.

Docket has no telemetry, and it switches off the tracing that its Python libraries would otherwise do when tracing variables
are set in your environment.
