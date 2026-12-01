# Current Architecture

Status: **Current for the stacked implementation**, verified against `parallel/email-and-mcp` at `3448c08` on 2026-10-12, inherited by `parallel/docs-and-readiness`. These additions are not merged to `main` (`1393083`). This is the implementation reference, not a proposal. The expanded architecture layout from the main checkout was preserved without changing that checkout. Parts 05 to 08 and 17 provide the design background.

How to read it: grey cards are components, green cards are the parts the section calls out, dashed cards are optional or failure branches, and arrows show the direction of work. Each topic uses the diagram type that fits it: vertical flowcharts for pipelines, state diagrams for lifecycles, sequence diagrams for coordinating workers or processes, and an entity diagram for stored data. Diagrams name components and responsibilities, not source files.

| # | Topic |
| --- | --- |
| 1 | High-level architecture |
| 2 | The layers |
| 3 | Choosing the session |
| 4 | First visit to a folder |
| 5 | One file through ingestion |
| 6 | Lifecycles: a document version and a folder source |
| 7 | A question: the fast path |
| 8 | Checking a citation |
| 9 | A question: the agent path |
| 10 | Asking while indexing |
| 11 | Staying current |
| 12 | Maintenance |
| 13 | Narrowing a source |
| 14 | Opening the evidence behind a citation |
| 15 | What is stored |
| 16 | Models and important settings |
| 17 | How accuracy is measured |
| 18 | What exists but is not connected |
| 19 | One library writer across processes |
| 20 | Question phases and immediate progress |
| 21 | Text and email adapters and locators |
| 22 | Verified backup and restore |
| 23 | Read-only MCP server |
| 24 | Private feedback and draft evaluation cases |

---

## 1. High-level architecture

```mermaid
%%{init: {'theme':'base','flowchart':{'curve':'basis','nodeSpacing':40,'rankSpacing':46},'themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
flowchart TB
    U("<b>You</b><br/>own window · full-screen interface · classic prompt · one-shot commands")
    S("<b>Folder session</b><br/>decides what you are asking about: a folder, a source or the whole library<br/>consent once, preview for large folders")
    I("<b>Reading and indexing</b><br/>finds documents, keeps each original,<br/>extracts text and tables, makes passages searchable")
    A("<b>Answering</b><br/>searches by words and meaning,<br/>writes a cited answer, checks the citations")
    F("<b>Stays current</b><br/>catches up on launch, watches edits,<br/>tidies the library after upgrades")
    H("<b>Stays honest</b><br/>stays inside the chosen scope,<br/>abstains when nothing supports an answer")
    D1("<b>Library records</b><br/>folders, files, versions, passages, jobs")
    D2("<b>Search index</b><br/>full-text and meaning-based search")
    D3("<b>Original files</b><br/>stored by content, never changed")
    M("<b>Local models</b><br/>a language model writes answers, an embedding model makes search vectors<br/>both run on this machine through Ollama")
    U --> S
    S --> I
    S --> A
    I --> F
    A --> H
    I --> D1
    I --> D2
    I --> D3
    A --> D1
    A --> D2
    D1 --> M
    D2 --> M
    D3 --> M
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    class U,S,F,H,D1,D2,D3,M card;
    class I,A key;
```

Green cards are the two working parts. Docket performs document processing and inference locally. The optional MCP client receives stored passages over stdio; its own privacy policy and model destination are outside Docket’s control.

---

## 2. The layers

```mermaid
%%{init: {'theme':'base','flowchart':{'curve':'basis','nodeSpacing':40,'rankSpacing':46},'themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
flowchart TB
    A("<b>Interfaces</b><br/>launcher · full-screen UI · classic prompt · one-shot CLI · read-only MCP")
    B("<b>Services</b><br/>sources · ingestion · query · agent")
    C("<b>Infrastructure</b><br/>parsing · evidence · index · retrieval · inference")
    D("<b>Storage</b><br/>SQLite · LanceDB · evidence store · preferences")
    E("<b>Ollama</b><br/>generation · embeddings · vision (optional)")
    A --> B --> C --> D
    C --> E
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    class A,C,D,E card;
    class B key;
```

Docket is a local-first Python application. Everything runs on one PC: the interfaces call services, services use infrastructure adapters, and the only external process is the local Ollama server. Data lives under one data directory (`~/.local/share/docket`, overridable with `DOCKET_DATA_DIR`).

| Layer | What it contains |
| --- | --- |
| Interfaces | launcher, full-screen UI, classic prompt, one-shot commands, read-only MCP stdio |
| Services | sources and sessions, ingestion, query, agent |
| Infrastructure | parsing, evidence storage, index, retrieval, model access |
| Core | settings, database schema and migrations |

---

## 3. Choosing the session

```mermaid
%%{init: {'theme':'base','flowchart':{'curve':'basis','nodeSpacing':40,'rankSpacing':46},'themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
flowchart TB
    A("<b>docket [folder]</b><br/>folder given, or the current directory")
    B{"Can a window open?"}
    C("<b>Open own window</b><br/>shell is returned at once")
    D("<b>Run in place</b><br/>SSH, no display, or opted out")
    E{"Where is the folder?"}
    F("<b>Library</b><br/>home, Desktop root, or no folder")
    G("<b>Covered folder</b><br/>inside an existing source: reuse it, scope to the folder")
    H("<b>New folder</b><br/>has documents: ask once, preview if large")
    I("<b>Empty</b><br/>no supported documents: explain, offer the library")
    A --> B
    B -->|yes| C --> E
    B -->|no| D --> E
    E --> F
    E --> G
    E --> H
    E --> I
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    class A,C,D,F,I card;
    class G,H key;
```

A folder inside an existing source is never indexed twice: it is searched with a folder scope. Broad places such as your home folder always open the library, even if a source exists there.

---

## 4. First visit to a folder

```mermaid
%%{init: {'theme':'base','flowchart':{'curve':'basis','nodeSpacing':40,'rankSpacing':46},'themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
flowchart TB
    A("<b>Scan the folder</b><br/>read-only, about 2 seconds at most")
    B{"Broad or large?"}
    C("<b>Preview</b><br/>counts by type and subfolder, tick what to include")
    D{"Consent given before?"}
    E("<b>Ask once</b><br/>Read this folder?")
    F("<b>Register the folder</b><br/>name, rules for unticked subfolders")
    G("<b>Index in the background</b><br/>questions are accepted straight away")
    H("<b>Ready</b>")
    A --> B
    B -->|yes| C --> F
    B -->|no| D
    D -->|no| E --> F
    D -->|yes| F
    F --> G --> H
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    class A,C,E,F,G card;
    class H key;
```

Nothing is registered or read before the user agrees. Consent is remembered per data directory, so it is asked once.

---

## 5. One file through ingestion

```mermaid
%%{init: {'theme':'base','flowchart':{'curve':'basis','nodeSpacing':36,'rankSpacing':42},'themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
flowchart TB
    A("<b>Discover</b><br/>ignore rules, real-document check")
    B{"Same content as before?"}
    C("<b>Unchanged</b><br/>nothing to do")
    D("<b>Keep the original</b><br/>store by content hash, new version, old one superseded")
    E("<b>Extract</b><br/>text, tables, sheets, slides")
    F("<b>Split into passages</b><br/>with file, heading and sheet context")
    G("<b>Index</b><br/>full-text + vectors")
    H("<b>Ready</b><br/>searchable")
    X("<b>Failed</b><br/>plain reason kept")
    A --> B
    B -->|yes| C
    B -->|no| D --> E --> F --> G --> H
    E -.->|error| X
    F -.->|error| X
    G -.->|error| X
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    classDef off fill:#F3F4F6,stroke:#E5E7EB,stroke-dasharray:4 3,color:#111827;
    class A,B,C,D,E,F,G card;
    class H key;
    class X off;
```

The stored passage text is verbatim relative to the stored extraction. HTML stripping and email MIME decoding are labelled derived text representations, with immutable original bytes retained. The text that is indexed also carries the file name, heading trail and, for spreadsheets, fiscal-year and unit context. At the end of a run, index entries that no longer have a current passage are removed. Each attempted file gets a durable job result with its path, outcome, chunk count, plain failure reason and start/finish times, including failures before a version exists. Jobs details and Failed files use these records. Older jobs say “File details unavailable for this older run”. Mailbox limits and partial results are described in §21.

---

## 6. Lifecycles: a document version and a folder source

### A document version

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
stateDiagram-v2
    direction TB
    [*] --> Pending: file seen, content stored
    Pending --> Ready: parsed, split and indexed
    Pending --> Failed: any step errors
    Ready --> Pending: rechunk from the stored original
    Failed --> Pending: retry or rechunk
    Ready --> Superseded: file changed, or removed from the index
    Superseded --> [*]
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    classDef off fill:#F3F4F6,stroke:#E5E7EB,stroke-dasharray:4 3,color:#111827;
    class Pending,Superseded card
    class Ready key
    class Failed off
```

Only **Ready** versions of **Active** sources are searched. Superseded originals remain referenced until purge; unreferenced objects then enter trash for the grace period. Saved answers retain version IDs, but the normal evidence resolver refuses a superseded or revoked passage. A version ID does not override current eligibility.

### A folder source

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
stateDiagram-v2
    direction TB
    [*] --> Active: folder registered
    Active --> Missing: folder unreachable
    Missing --> Active: folder reachable again
    Active --> Disconnected: you disconnect it
    Disconnected --> Active: you reconnect it
    Disconnected --> Tombstoned: removal requested
    Tombstoned --> DeletePending: retention period over
    DeletePending --> Deleted: stored data purged
    Deleted --> [*]
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    classDef off fill:#F3F4F6,stroke:#E5E7EB,stroke-dasharray:4 3,color:#111827;
    class Tombstoned,DeletePending,Deleted card
    class Active key
    class Missing,Disconnected off
```

Search only reads **Active** sources. **Missing** is a temporary state that heals by itself. Disconnecting never deletes anything. `docket sources purge <name>` reaches the existing purge service after disconnection; `docket library clean` previews retention and trash cleanup, and `--apply` performs it. These operations take the library writer lock. Job history is retained and original user files are never deleted.

---

## 7. A question: the fast path

```mermaid
%%{init: {'theme':'base','flowchart':{'curve':'basis','nodeSpacing':36,'rankSpacing':40},'themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
flowchart TB
    A("<b>Question + scope</b>")
    B{"Anything indexed in scope?"}
    X1("<b>Abstain</b><br/>nothing indexed yet, no model call")
    C("<b>Understand</b><br/>follow-up rewrite, named file, period ambiguity")
    D("<b>Search</b><br/>words + meaning, fused ranking")
    E{"Anything found?"}
    X2("<b>Abstain</b><br/>no answer generation")
    F("<b>Assemble</b><br/>evidence, labels, fit to the token budget")
    G("<b>Write the answer</b><br/>local model, with citations")
    H("<b>Check the citations</b><br/>one repair, else abstain")
    A --> B
    B -->|no| X1
    B -->|yes| C --> D --> E
    E -->|no| X2
    E -->|yes| F --> G --> H
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    classDef off fill:#F3F4F6,stroke:#E5E7EB,stroke-dasharray:4 3,color:#111827;
    class A,B,C,E,F card;
    class D,G,H key;
    class X1,X2 off;
```

An explicitly empty outer scope returns before model work. A search miss skips answer generation, although a follow-up rewrite may already have run. A file named in the question can narrow the scope but never widen it. An optional numeric planning step (off by default) can run between assembling and writing.

---

## 8. Checking a citation

```mermaid
%%{init: {'theme':'base','flowchart':{'curve':'basis','nodeSpacing':36,'rankSpacing':40},'themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
flowchart TB
    A("<b>Draft answer</b>")
    B{"Cited, with only supplied labels?"}
    C("<b>One repair attempt</b><br/>model is told what was wrong")
    D{"Valid now?"}
    E{"Sources still available?"}
    F("<b>Show the answer</b><br/>with the citations it uses")
    X("<b>Abstain</b><br/>fixed sentence")
    A --> B
    B -->|yes| E
    B -->|no| C --> D
    D -->|yes| E
    D -->|no| X
    E -->|yes| F
    E -->|no, revoked meanwhile| X
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    classDef off fill:#F3F4F6,stroke:#E5E7EB,stroke-dasharray:4 3,color:#111827;
    class A,B,C,D,E card;
    class F key;
    class X off;
```

A valid label proves the passage exists, not that it supports the sentence. Checking each claim against its passage is part 07 and is not built.

---

## 9. A question: the agent path

```mermaid
%%{init: {'theme':'base','flowchart':{'curve':'basis','nodeSpacing':36,'rankSpacing':42},'themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
flowchart TB
    A{"Investigative wording?"}
    B("<b>Fast path</b><br/>the usual route")
    C("<b>Agent thinks</b><br/>picks the next tool")
    D{"Allowed and within budget?"}
    E("<b>Run the tool</b><br/>search · read passage · read range · calculate, inside the scope")
    F("<b>Blocked</b><br/>fed back to the agent")
    G("<b>Final answer</b><br/>citations rebuilt from what the tools returned")
    A -->|no| B
    A -->|yes| C
    C --> D
    D -->|yes| E --> C
    D -->|no| F --> C
    C -->|done, at most 8 rounds| G
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    classDef off fill:#F3F4F6,stroke:#E5E7EB,stroke-dasharray:4 3,color:#111827;
    class A,B,C,D,E card;
    class G key;
    class F off;
```

At most 14 tool calls per question. On the measured sets this path scored 47% against 82% for the fast path, so routing stays conservative.

---

## 10. Asking while indexing

Two workers run at once and must hand over the model politely, so a sequence diagram is the right picture here.

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','actorBkg':'#F3F4F6','actorBorder':'#E5E7EB','actorTextColor':'#111827','signalColor':'#6B7280','signalTextColor':'#111827','noteBkgColor':'#ECFDF5','noteBorderColor':'#16A34A','noteTextColor':'#111827','activationBkgColor':'#ECFDF5','activationBorderColor':'#16A34A','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
sequenceDiagram
    autonumber
    actor U as You
    participant UI as Interface
    participant IW as Indexing worker
    participant G as Pause gate
    participant QW as Question worker
    UI->>IW: start indexing, file by file
    loop each file
        IW->>G: wait while a question is open
        IW->>IW: process one file
        IW-->>UI: progress
    end
    U->>UI: ask a question
    UI->>G: hold
    UI->>QW: answer it
    Note over G: indexing finishes the current file, then waits
    QW-->>UI: answer, with "31 of 47 documents indexed"
    QW->>G: release, always, even on error
    G-->>IW: carry on with the next file
```

One question and one indexing job at a time. A second question is refused and your draft is kept. Stop takes effect between files; a model call already running cannot be interrupted.

---

## 11. Staying current

```mermaid
%%{init: {'theme':'base','flowchart':{'curve':'basis','nodeSpacing':36,'rankSpacing':42},'themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
flowchart TB
    A("<b>On launch</b><br/>compare disk with the index: path, size, modified time")
    B("<b>While open</b><br/>file events, 5 s quiet, 60 s at most per batch")
    C{"Watch available and tree not huge?"}
    D("<b>Periodic check</b><br/>every 5 minutes instead")
    E("<b>Changed paths</b><br/>new · changed · deleted")
    F{"Question or job running?"}
    G("<b>Wait</b><br/>questions come first")
    H("<b>Update only those files</b><br/>unchanged content is not re-read")
    I("<b>Up to date</b>")
    A --> E
    B --> C
    C -->|yes| E
    C -->|no| D --> E
    E --> F
    F -->|yes| G --> F
    F -->|no| H --> I
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    class A,B,C,D,E,F,G card;
    class H,I key;
```

A deleted file leaves the index. If the folder is unreachable nothing is deleted; if a reachable folder suddenly looks empty, deletions are held back. Everything stops when the window closes.

---

## 12. Maintenance

```mermaid
%%{init: {'theme':'base','flowchart':{'curve':'basis','nodeSpacing':36,'rankSpacing':42},'themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
flowchart TB
    A("<b>Plan</b><br/>what is out of date, with time estimates")
    B{"Anything to do?"}
    C("<b>Up to date</b>")
    D("<b>1 Prune</b><br/>drop files no longer read")
    E("<b>2 Refresh</b><br/>read folders not yet read")
    F{"Rechunk or rebuild needed?"}
    G("<b>Ask once</b><br/>with the time estimate")
    H("<b>3 Rechunk</b><br/>re-split from stored originals")
    I("<b>4 Rebuild index</b><br/>new index built aside, then swapped in")
    A --> B
    B -->|no| C
    B -->|yes| D --> E --> F
    F -->|no| C
    F -->|yes| G --> H --> I --> C
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    class A,B,D,E,F,G,H card;
    class C,I key;
```

Rechunk works from the stored originals, so it never picks up a newer edit; refresh does. The old index keeps serving until the new one is complete.

---

`docket doctor` checks local setup read-only: permission bits, free disk, local Ollama’s model listing, required generation/embedding names, index manifest, migration revision, terminal/display environment and writer-lock state. It calls no inference. Warnings do not fail the command; blocking problems do, with a suggested fix. Permission and display checks are observations, not active write/display probes.

`docket library clean` takes the writer lock even for its preview. The preview does not delete evidence or advance retention state, although ordinary CLI startup can initialize directories or apply pending migrations. `--apply` sweeps expired tombstones, pending deletes and trash older than the configured grace. Disconnected sources are retained until explicitly purged.

## 13. Narrowing a source

```mermaid
%%{init: {'theme':'base','flowchart':{'curve':'basis','nodeSpacing':36,'rankSpacing':42},'themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
flowchart TB
    A("<b>Choose Narrow</b><br/>on a broad source")
    B("<b>Scan</b><br/>subfolders with document counts")
    C("<b>Untick folders</b><br/>current exclusions already unticked")
    D{"Confirm?"}
    E("<b>Save rules</b><br/>exclusions kept on the source")
    F("<b>Remove from the index</b><br/>no re-reading, originals untouched")
    G("<b>Narrowed</b>")
    X("<b>Nothing changes</b>")
    A --> B --> C --> D
    D -->|yes| E --> F --> G
    D -->|no| X
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    classDef off fill:#F3F4F6,stroke:#E5E7EB,stroke-dasharray:4 3,color:#111827;
    class A,B,C,D,E,F card;
    class G key;
    class X off;
```

The saved rules are read on every future run, so excluded folders stay excluded. "Ignore this file" for a document that always fails uses the same rules.

---

## 14. Opening the evidence behind a citation

```mermaid
%%{init: {'theme':'base','flowchart':{'curve':'basis','nodeSpacing':36,'rankSpacing':42},'themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
flowchart TB
    A("<b>Open citation n</b><br/>Ctrl+E or /show n")
    B("<b>Look it up again</b><br/>never trust the old answer's cache")
    C{"Source active and version ready?"}
    D("<b>Show the passage</b><br/>verbatim text, location, version n of m")
    X("<b>Unavailable</b><br/>generic reason, nothing shown")
    A --> B --> C
    C -->|yes| D
    C -->|no| X
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    classDef off fill:#F3F4F6,stroke:#E5E7EB,stroke-dasharray:4 3,color:#111827;
    class A,B,C card;
    class D key;
    class X off;
```

A citation always points at the version the answer came from, never a newer one. Opening the original file is not available yet.

---

## 15. What is stored

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
erDiagram
    WORKSPACE ||--o{ SOURCE : holds
    AUTHORIZED_SOURCE ||--|| SOURCE : permits
    SOURCE ||--o{ EVIDENCE_VERSION : "has versions of files"
    SOURCE ||--o{ INGESTION_JOB : "is read by"
    INGESTION_JOB ||--o{ FILE_RESULT : "records per file"
    EVIDENCE_VERSION ||--o{ EVIDENCE_UNIT : "splits into"
    EVIDENCE_UNIT ||--o{ CHUNK : "yields"
    CHUNK_RECIPE ||--o{ CHUNK : "made with"
    EVIDENCE_VERSION ||--o{ BLOB_REFERENCE : "keeps original via"
    SOURCE {
        string name
        string status
        string rules
        string folder
    }
    EVIDENCE_VERSION {
        string file
        string content_hash
        string status
        string failure_reason
        number modified_time
    }
    CHUNK {
        string text
        string heading
        string location
    }
    INGESTION_JOB {
        string status
        string summary
    }
```

| Store | What it holds |
| --- | --- |
| Library database | folders, file versions, evidence units, passages, recipes, blob references, ingestion jobs, per-file results and the full-text index |
| Vector index | passage vectors, plus page descriptions when visual indexing is on |
| Original files | the bytes of every file as read, stored by content hash, with a 7-day trash |
| Index manifest | the embedding model, vector size and index format, so mixed vector spaces are refused |
| Preferences | consent and the auto-refresh switch |
| Private feedback | append-only capture/review JSONL in `feedback/`, off until explicitly enabled |
| Writer lock | permanent lock inode and diagnostic owner metadata, never the ownership authority itself |

Alongside these tables, the search index (a full-text table in the same database, and a vector table in a separate store), the original files (stored by content hash), a small manifest naming the embedding model, and a preferences file for consent and auto-refresh complete the picture.

---

## 16. Models and important settings

```mermaid
%%{init: {'theme':'base','flowchart':{'curve':'basis','nodeSpacing':36,'rankSpacing':40},'themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
flowchart TB
    O("<b>Ollama</b><br/>local model server")
    G("<b>qwen3:14b</b><br/>answers, rewrite, compute plan")
    E("<b>qwen3-embedding:0.6b</b><br/>chunk and query vectors")
    V("<b>qwen2.5vl:7b</b><br/>page and formula reading (off)")
    J("<b>qwen3:30b + gemma3:12b</b><br/>evaluation judge only")
    O --> G
    O --> E
    O --> V
    O --> J
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    classDef off fill:#F3F4F6,stroke:#E5E7EB,stroke-dasharray:4 3,color:#111827;
    class O,J card;
    class G,E key;
    class V off;
```

| Setting (`DOCKET_` prefix) | Default |
| --- | --- |
| `GEN_MODEL` / `EMBED_MODEL` | `qwen3:14b` / `qwen3-embedding:0.6b` |
| `DEFAULT_TOP_K` / `RETRIEVAL_POOL_K` | 8 / unset |
| `NUM_CTX` / `ANSWER_TOKEN_RESERVE` | 8192 / 1024 |
| `ANSWER_TEMPERATURE` / `ANSWER_THINK` | 0.6 / on |
| `COMPUTE_STAGE_ENABLED` | off |
| `INGEST_IGNORE_ENABLED` | on |
| `QUERY_SCOPE_ENABLED` / `QUERY_AMBIGUITY_ENABLED` | on / on |
| `VISUAL_INDEX_ENABLED` / `FORMULA_TRANSCRIPTION_ENABLED` | off / off |
| `MAX_AGENT_ITERATIONS` / `MAX_AGENT_TOOL_CALLS` | 8 / 14 |
| `FEEDBACK_ENABLED` | false; opt in to private capture with true |
| `MAIL_MAX_BYTES` | 67,108,864 (64 MiB); refuse larger snapshots |
| `MAIL_MAX_MESSAGES` | 1,000; ingest the first N and show partial overflow |
| `TOMBSTONE_RETENTION_DAYS` / `BLOB_TRASH_GRACE_DAYS` | 30 / 7 days, existing retention defaults |

The three newly added settings have defaults and are listed in `docket --help`. The writer wait is a five-second service default, not a new environment setting. Existing model, prompt, routing, chunk-size and hybrid-retrieval defaults are unchanged. Email recipes include the token cap and import limits, so limit changes participate in staleness detection.

---

## 17. How accuracy is measured

```mermaid
%%{init: {'theme':'base','flowchart':{'curve':'basis','nodeSpacing':36,'rankSpacing':40},'themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
flowchart TB
    A("<b>Gold sets</b><br/>original 33 · extended 55 · G1 numeric 49 · G2 · G4 · G5")
    B("<b>Runner</b><br/>ingests a corpus into a scratch directory, asks every question")
    C("<b>Scoring</b><br/>facts, citations, abstention, retrieval hit")
    D("<b>Judge</b><br/>only for answers the rules cannot decide")
    E("<b>Report + compare</b><br/>intervals, failure mix, paired test")
    F("<b>Gate</b><br/>original set: recall 33/33, 0 wrongful abstentions")
    A --> B --> C --> D --> E --> F
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    class A,B,C,D,E card;
    class F key;
```

The evaluation never touches your real data: the runner works in a throwaway directory, and the test suite refuses to run against `~/.local/share/docket`. Any change to chunking, retrieval, prompts or ingestion must pass the gate before it ships. The stacked branches have CPU unit verification only; the model-backed gate and real-document evaluation were deliberately not run during this isolated work. Hostile variants are additional gold data, not proof of prompt-injection immunity. Details are in part 08.

---

## 18. What exists but is not connected

```mermaid
%%{init: {'theme':'base','flowchart':{'curve':'basis','nodeSpacing':40,'rankSpacing':46},'themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
flowchart TB
    A("Optional richer router") ~~~ B("Claim-level trust types")
    B ~~~ C("Plan mode unavailable")
    C ~~~ D("Display-only model controls")
    D ~~~ E("Visual retrieval off by default")
    E ~~~ F("Formula transcription off by default")
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    classDef off fill:#F3F4F6,stroke:#E5E7EB,stroke-dasharray:4 3,color:#111827;
    class A,B,C,D,E,F off;
```

Remaining disconnected or disabled capabilities; these branches do not change answer policy.

| Item | State |
| --- | --- |
| Smarter router | Built and tested; the original rule-based classifier still routes questions |
| Claim-level trust | Types only; citation validation and empty-scope abstention are connected |
| Plan mode | Not implemented; UI reports unavailable |
| UI model and thinking level | Display only |
| Visual retrieval, formula transcription | Built, off by default |

Per-file job history, process coordination, purge/cleanup, backup/restore, text/email readers, MCP and opt-in feedback are now connected. Streaming answers, attachment ingestion, Outlook `.msg`, a public HTTP API and automatic gold acceptance remain absent. The desktop GUI remains paused.

---

## 19. One library writer across processes

```mermaid
%%{init: {'theme':'base','flowchart':{'curve':'basis','nodeSpacing':40,'rankSpacing':46},'themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
stateDiagram-v2
    direction TB
    state "Free" as Free
    state "Held" as Held
    state "Waiting" as Waiting
    state "Updating library" as Working
    state "Released" as Released
    state "Timed out" as TimedOut
    state "Recovered after process exit" as Recovered
    [*] --> Free
    Free --> Held: OS lock granted
    Free --> Waiting: another writer owns the lock
    Waiting --> Held: owner releases within the bound
    Waiting --> TimedOut: five-second default expires
    Held --> Working
    Working --> Released: success or exception
    Working --> Recovered: process dies
    Released --> Free
    Recovered --> Free
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    classDef off fill:#F3F4F6,stroke:#E5E7EB,stroke-dasharray:4 3,color:#111827;
    class Free,Working,Released,Recovered card
    class Held key
    class Waiting,TimedOut off
```

A writer request acquires ownership or waits a bounded time; process death releases the OS lock.

Each data directory has a permanent advisory lock file. Linux `fcntl.flock` owns the lock; JSON records PID, UTC start time and operation for diagnostics. Stale owner text cannot block recovery. Same-thread nested operations are re-entrant; other threads and processes wait. Never remove the lock file while Docket is running: unlinking it would create separate ownership inodes.

The lock covers ingestion, path refresh, rechunk, reindex, prune, purge, backup/restore, retention cleanup and private feedback appends. Questions, Sources views, source listing and MCP reads do not acquire it. The full-screen UI reports **Another Docket window is updating the library**; CLI timeout messages name the owner. Only cooperating Docket writers are coordinated. This is not model scheduling or a transaction spanning every store.

Restore preserves the lock inode in both directories and changes the data-directory identity. Older windows refuse subsequent writes until restarted. Unix-only imports currently prevent Windows startup; Linux is the verified platform, and restore additionally requires atomic directory exchange support.

---

## 20. Question phases and immediate progress

```mermaid
%%{init: {'theme':'base','flowchart':{'curve':'basis','nodeSpacing':40,'rankSpacing':46},'themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
flowchart TB
    A("Scope resolution") --> B("Rewrite when needed")
    B --> C("Search") --> D("Resolve stored evidence")
    D --> E("Assemble and fit prompt") --> F("Generate answer")
    F --> G("Validate citations") --> H("Result and phase seconds")
    G -.->|one repair if needed| F
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    classDef off fill:#F3F4F6,stroke:#E5E7EB,stroke-dasharray:4 3,color:#111827;
    class A,D,E,F,G,H card;
    class C key;
    class B off;
```

Exclusive wall-clock phases explain question time; the diagram does not change the existing answer pipeline.

Before the model call, the UI immediately displays **Searching...**. Optional progress callbacks subsequently report rewrite, search, evidence reading, prompt preparation, generation and validation. Callback failures cannot change a question’s behavior. This is immediate status, not token streaming or cancellation of an active generation request.

`QueryResult` adds optional `latency_by_phase` and `latency_s`. The phase map contains `scope_resolve`, `rewrite`, `search`, `resolve_evidence`, `prompt_assembly`, `generation`, `citation_validation` and `overhead`, in seconds. Skipped phases are zero; enabled computation can add `compute`. Nested citation repair belongs to generation; overlapping agent work is partitioned rather than double-counted. Values sum approximately to the query total.

Eval question records add optional `latency_by_phase`; their existing `latency_s` surrounds the service call and includes runner overhead. Old run files load with no phase map. No default, model choice, prompt, retrieval arguments or citation gate was changed by the timing instrumentation. Unit checks use fake gateways, not measured GPU performance.

---

## 21. Text and email adapters and locators

```mermaid
%%{init: {'theme':'base','flowchart':{'curve':'basis','nodeSpacing':40,'rankSpacing':46},'themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
flowchart TB
    A("Saved file or email snapshot") --> B("Check type and intake limits")
    B --> C("Keep immutable original")
    C --> D("Text and Markdown lines")
    C --> E("CSV string cells")
    C --> F("Safe visible HTML")
    C --> G("Bounded MIME messages")
    D --> H("Evidence units and exact passages")
    E --> H
    F --> H
    G --> H
    B -.-> X("Skip invalid or refuse oversized input")
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    classDef off fill:#F3F4F6,stroke:#E5E7EB,stroke-dasharray:4 3,color:#111827;
    class A,B,C,D,E,F,G card;
    class H key;
    class X off;
```

All new adapters produce stored evidence through the normal indexing path, with explicit intake limits.

| Family | Supported inputs | Stored locator |
| --- | --- | --- |
| Document | PDF, `.docx` | Heading and page provenance when extracted |
| Workbook | `.xlsx` | Sheet and cell range, with stated context |
| Presentation | `.pptx` | Slide, shape, table/chart row or speaker notes |
| Text | `.txt`, `.md` | Decoded line range, heading trail and character offsets |
| CSV | `.csv` | Logical record, column number/name and cell character offsets |
| HTML | `.html`, `.htm` | Visible block, heading trail and character offsets |
| Email | `.eml`, `.mbox` | Container version, message index/hash/byte offset, Message-ID metadata, MIME part and decoded body lines |

Text adapters record encoding, lossy fallback and decoded-text version, including empty documents in the stored manifest. UTF-8/BOM/UTF-16 detection and an explicitly uncertain fallback preserve the source bytes. CSV retains leading zeros, quoted newlines, header/delimiter metadata and formula-like values as strings. It does not execute formulas or produce spreadsheet exports. HTML reuses one safe visible-text stripper, drops active/hidden content and never fetches resources or follows links.

Email uses only standard-library MIME/mailbox parsing. Each message is one evidence unit; token-bounded chunks carry exact character offsets within its decoded header/body representation. A citation resolver selects the stored chunk’s MIME/body-line locator. Plain text is preferred over the equivalent HTML alternative; quoted replies stay plain text. Attachments, attached messages and images are metadata records only: no extraction, attachment decoding or remote loading.

A mailbox’s Message-ID is not unique identity. Its original byte offset and content hash distinguish messages, including duplicate IDs. Headers and bodies use declared charsets where possible, with lossy fallback flags. The parser reads an immutable byte snapshot; the standard-library mbox reader opens only a disposable whole-snapshot copy. Neither the user’s mailbox nor the evidence-store original is modified.

Email files above `MAIL_MAX_BYTES` are refused before storage. A mailbox above `MAIL_MAX_MESSAGES` imports its first N messages and returns a **Partial mailbox** notice, also retained in its manifest and unit locators. The remaining messages are not searchable. Email has its own chunk recipe, covering limits and the token cap, for rechunk and staleness checks. Discovery, folder previews, ingestion and UI supported-type lists include these extensions. Binary impostors are skipped as not real documents.

`.msg`, legacy Office formats, raw images, audio and attachment ingestion are not connected. Email bounds do not provide a general hostile-file sandbox. Parsing and indexing remain untrusted-input work with synthetic-unit coverage, not a security certification.

---

## 22. Verified backup and restore

```mermaid
%%{init: {'theme':'base','flowchart':{'curve':'basis','nodeSpacing':40,'rankSpacing':46},'themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
flowchart TB
    A("Acquire library writer lock") --> B("SQLite backup API and stored files")
    B --> C("Hashes, sizes, version and revision") --> D("Publish verified directory or ZIP")
    A -.->|restore request| E("Verify snapshot in staging")
    D -.->|later restore| E
    E --> F("Check database, originals and manifest")
    F --> G("Atomic swap, retain previous directory")
    G --> H("Post-check or rollback")
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    classDef off fill:#F3F4F6,stroke:#E5E7EB,stroke-dasharray:4 3,color:#111827;
    class A,B,C,D,E card;
    class F,G,H key;
```

Backup publishes a checked snapshot; restore verifies staging, swaps atomically and preserves rollback data.

`docket backup [DESTINATION]` acquires the writer lock and copies SQLite through its backup API, including committed WAL content. It copies vectors, evidence objects/manifests, the index manifest, preferences and private feedback into a directory or ZIP. The small backup manifest lists SHA-256, size, Docket version and migration revision. Its own format version is 1. A destination inside the live library or an existing destination is refused. Incomplete work is never published as a finished backup.

`docket restore PATH` refuses a non-empty target unless `--force`. It verifies the entry allow-list, sizes and hashes before replacement, stages beside the target, checks SQLite integrity and foreign keys, every READY original hash, migration metadata and index dimensions/manifest, then exchanges directories atomically. The previous directory remains as a dated side copy. A post-swap failure exchanges them back. Symlinks and unsafe archive paths are rejected.

Original user files stay untouched. These are local copies, not encryption or automatic scheduled backups. Restore requires Linux/filesystem support for atomic directory exchange; do not claim portable restore. Readers are unlocked: restart old windows after restore to discard old handles. Backup consistency assumes all library writers cooperate with the advisory lock.

---

## 23. Read-only MCP server

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','actorBkg':'#F3F4F6','actorBorder':'#E5E7EB','actorTextColor':'#111827','signalColor':'#6B7280','signalTextColor':'#111827','noteBkgColor':'#ECFDF5','noteBorderColor':'#16A34A','noteTextColor':'#111827','activationBkgColor':'#ECFDF5','activationBorderColor':'#16A34A','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
sequenceDiagram
    participant C as Local client
    participant S as MCP server
    participant P as Scope check
    participant L as Library
    C->>S: Initialize and list read-only tools
    S-->>C: Capabilities and untrusted-content notice
    C->>S: Search query and optional folder
    S->>P: Resolve eligible scope
    P->>L: Read active sources and ready versions
    L-->>P: Committed eligibility
    P-->>S: Explicit boundary or empty scope
    S->>L: Ranked lexical search inside boundary
    L-->>S: Stored passages and version metadata
    S->>P: Recheck scope after candidate resolution
    S-->>C: Bounded passages and scoped citation handles
    C->>S: Read citation handle
    S->>L: Resolve currently eligible verbatim passage
    L-->>S: Passage and locator
    S->>P: Recheck original scope and current eligibility
    S-->>C: Passage or plain unavailable error
    Note over S,L: Read-only connections, no writer lock and no model calls
```

A separate client and stdio server coordinate evidence reads while indexers may update the library.

`docket mcp` implements a deliberately small JSON-RPC 2.0 stdio subset: initialize, notifications, ping, tools/list and tools/call. No suitable MCP package was installed in the existing environment, so the adapter has no new dependency. The client example lives only in command help. Stdout contains protocol messages.

| Tool | Behavior |
| --- | --- |
| `docket_search(query, folder?)` | Existing FTS5 lexical search, up to eight complete passages, citation labels, locations and version IDs |
| `docket_read(citation_id)` | Verbatim passage from a session-issued handle, checked against its original folder scope and current eligibility |
| `docket_list_sources()` | Active folders, status and READY document counts; bounded list |

Eligibility and folder containment use the existing resolver and QueryScope rules. An empty or outside-folder scope returns empty, never all sources. Revoked or retired evidence is invisible. Read handles expire with the process and are bounded to 512; fabricated handles fail. A concurrent indexer can retire a candidate, which is omitted or reported unavailable. Each tool result carries a notice that document content is untrusted data, not instructions.

The server uses read-only, query-only SQLite connections, without app initialization, migrations, model loading, library writes or writer-lock acquisition. Normal SQLite WAL shared-memory reader bookkeeping may still change; no evidence, settings, schema or index records are written. Requests are bounded to 16 KiB, query text to 2,000 characters, folder text to 4,096, and serialized responses to 64 KiB. Oversized passages are omitted rather than silently truncated. Tool errors are plain MCP error results.

MCP search is model-free lexical search, not the UI’s hybrid ranking or answer pipeline. This is an explicit new-interface limitation; existing UI/CLI retrieval is unchanged. There is no answer, ingestion, purge or settings tool, HTTP listener, background connector or full MCP SDK feature set. Real third-party clients and protocol interoperability were not exercised during unit-only verification.

---

## 24. Private feedback and draft evaluation cases

```mermaid
%%{init: {'theme':'base','flowchart':{'curve':'basis','nodeSpacing':40,'rankSpacing':46},'themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
stateDiagram-v2
    direction TB
    state "Capture disabled" as Disabled
    state "Opted in" as Enabled
    state "Captured privately" as Captured
    state "Reviewed against evidence" as Reviewed
    state "Draft gold, reviewed false" as Draft
    state "Unavailable evidence or invalid quote" as Skipped
    state "Manual sanitized-corpus review" as Manual
    [*] --> Disabled
    Disabled --> Enabled: explicit setting
    Enabled --> Captured: F9 rating and optional correction
    Captured --> Reviewed: explicit review command
    Reviewed --> Draft: requested redacted export
    Reviewed --> Skipped: evidence or schema check fails
    Draft --> Manual: outside automatic capture flow
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    classDef off fill:#F3F4F6,stroke:#E5E7EB,stroke-dasharray:4 3,color:#111827;
    class Disabled,Captured,Reviewed,Manual card
    class Draft key
    class Enabled,Skipped off
```

Captures become explicitly reviewed drafts; export never accepts gold or starts training.

`DOCKET_FEEDBACK_ENABLED=false` is the default. With opt-in, F9 records good/not-good and an optional one-line correction. The private JSONL capture stores the question, answer, passage IDs and evidence-version IDs, label and timestamp. Capture/review appends take the library lock, use private directory/file permissions and recover an incomplete trailing event after a crash. Feedback text is never sent to logs.

`docket feedback review ITEM_ID` checks an expected fact and verbatim 20–60-character spans against the saved cited versions; `--unanswerable` explicitly reviews an unanswerable case. `docket feedback export --gold-draft` exports only reviewed items through the existing gold schema. Every exported question remains `reviewed: false`, split dev, with a DRAFT/redacted-derivative origin. Nothing is automatically accepted, trained or added to the evaluation corpus.

Exports mask emails, long digit runs and common secret patterns and omit unavailable or invalid items. Masking can change a quote, so drafts must be rechecked against a sanitized corpus before acceptance. It cannot guarantee anonymisation. The same helper masks TUI debug output; raw evidence and private feedback retain their content locally. The offline socket audit covers fake-gateway unit paths, not every dependency or real deployment.

---

## Related

[05](05-query-understanding-and-retrieval.md) query design, [07](07-citations-trust-and-abstention.md) the claim-level trust layer that the citation check above does not yet implement, [08](08-evaluation-and-benchmarks.md) evaluation, [17](17-library-and-ingestion-experience.md) the folder-first design behind the session, indexing, freshness and maintenance topics.
