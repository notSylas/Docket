# Docket: from local build to production

Written 28 December 2026 from branch `rust-app` at `aff82e04`. This is the starting point for anyone, person or coding
agent, who picks Docket up in a new environment.

Claims in these documents are marked **Verified** (read in code or official documentation), **Proposed** (a design that is
not built) or **Unverified**. No build, test or model call was made while writing. Document 05 reports
measurements recorded earlier.

## Before you move to another machine

GitHub does not yet have the latest work. These documents are committed on the local `rust-app`, which was already 16
commits ahead of `origin/rust-app` before them. **Push `rust-app` first**, or a fresh clone will be missing all of it.

## Reading order

| Document | Answers |
|---|---|
| [04. Architecture and production readiness](04-architecture-context-and-production-readiness.md) | What the product is, how the code works, what must never be weakened, what is missing |
| [02. Model server and configuration](02-model-server-and-configuration.md) | How to set up Ollama on one machine, a shared on-prem server or an air-gapped site, and every setting |
| [03. Installation and user workflows](03-installation-and-user-workflows.md) | Running from source, today's package, target installers, each user and administrator workflow |
| [01. Porting to Windows and macOS](01-platform-porting.md) | Every Linux dependency in the code, its replacement, effort and porting order |
| [05. Speed and accuracy report](05-performance-and-accuracy-report.md) | Recorded timings by phase, accuracy, gaps and how to improve |
| [07. Microsoft 365 access request](07-microsoft-365-access-request.md) | One page for the IT administrator: read-only Outlook and Teams permissions |

## The short answer

| Question | Today |
|---|---|
| Does it run on Linux? | Yes, from source. An experimental package exists. |
| Does it run on Windows or macOS? | No. This is a porting project, not only packaging. |
| Can Windows or macOS host the model server? | Yes, Ollama runs on both. |
| Does everything stay local? | By default. Internet lookup, Gmail, a remote model server and model downloads are the exceptions. |
| Is it ready for production? | No. It is experimental and not qualified. |

## Target picture (Proposed)

```mermaid
flowchart TD
  A["User installs Docket<br/>one signed installer"]:::card
  B["First run<br/>choose library and model server"]:::card
  C["Add documents<br/>parsed and indexed on the computer"]:::card
  D["Ask<br/>answer with sources, or says it does not know"]:::card
  E["Approve any change<br/>before it happens"]:::card
  F["Back up, upgrade, move<br/>library stays with the user"]:::card
  A --> B --> C --> D --> E --> F
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
```

```mermaid
flowchart TD
  U["Each user's computer<br/>window, service, documents, index"]:::card
  P["Encrypted, authenticated proxy<br/>shared-server setup only"]:::card
  O["Model server<br/>same computer or on-prem GPU server"]:::card
  U --> P --> O
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
```

In the shared-server setup, document passages and questions travel to that server. Memory search still needs a local
model server on each computer, or it matches words only (document 02).

## Roadmap

This combines the plans in documents 01, 03 and 04. All of it is Proposed.

```mermaid
flowchart TD
  P0["1. Make the clone trustworthy<br/>push, fix model list, rehearse on a clean machine"]:::card
  P1["2. Make Linux safe for a first user<br/>tests green, accuracy measured, logs, licences"]:::card
  P2["3. Ship Linux<br/>signed package, updates, backup proven"]:::card
  P3["4. Separate the operating system code<br/>done on Linux first"]:::card
  P4["5. Port the first other system<br/>service, sandbox, window, installer"]:::card
  P5["6. Port the second system"]:::card
  P6["7. Voice, browser, computer control<br/>on the new systems"]:::card
  P0 --> P1 --> P2 --> P3 --> P4 --> P5 --> P6
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
```

Step details and acceptance checks: [04, section 9](04-architecture-context-and-production-readiness.md) for steps 1 to 3,
[01, section 10](01-platform-porting.md) for steps 4 to 7.

## Decisions for the owner

| Decision | Suggestion | Why it matters |
|---|---|---|
| Which system to port first | macOS, unless your users are on Windows | macOS is closer to Linux. With current versions it means Apple silicon and macOS 14 or later. |
| Is Windows through WSL2 enough for a first release? | Try it as a trial only; it is untested | It may avoid most of the Windows port. |
| One computer per user, or a shared model server? | Start with one computer per user | A shared server needs a proxy, tokens and a certificate, and some features still need a local model. |
| Show refused calculations labelled "not verified"? | Decide before any outside user | They are shown by default today (`DOCKET_UNVERIFIED_CALC=off` hides them). |
| Which licences are acceptable to ship? | Get legal review | NVIDIA wheels, a GPL speech component, the default voice and several model licences (document 04, section 8.6). |

## Traps found while writing

- Fixed after the documents were written: the model installer now follows the configured models. Passages in documents
  02 and 04 that say it requires `qwen3:14b` are out of date.
- The default question path, the planner and memory search speak only to Ollama. OpenAI-compatible servers work only on
  the Python path.
- Folder paths containing spaces break the launch commands, which affects standard Windows and macOS locations.
- A source run and the installed package keep conversations and memory in different folders of the library.
- Set `OLLAMA_NO_CLOUD=1` on the model server, so that a "local" server cannot run a cloud model.
- `rust_execution` (table arithmetic on the Python path) and `DOCKET_QUERY_EXECUTION` (who answers questions) are separate
  switches.

## Starting on a new machine

1. Clone `https://github.com/notSylas/Docket` and check out `rust-app`, after the push above.
2. Read `AGENTS.md`, then document 04, sections 0 and 10.
3. Follow [document 03, section 2](03-installation-and-user-workflows.md) to run from source on Linux. Models,
   environments and some vendored folders are not in Git.
4. Use test documents only until the step 2 checks pass.

A coding agent can be started with: "Read AGENTS.md and docs/production/README.md, then continue the roadmap at step 1."
