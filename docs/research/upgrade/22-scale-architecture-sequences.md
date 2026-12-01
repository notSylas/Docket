# Scale architecture: end-to-end sequences (proposed)

Status: **proposal, not built.** It follows the approved plan for a 100-500 GB library per person on one 16 GB GPU machine, with the answer model fixed at `qwen3:14b`. Step 0 (measurements) is running and Step 1 (scale fixes) has started on a separate branch, so any number or ordering here can change once the measurements arrive.

How to read the tags on each message:
- **no tag**: exists in Docket today
- **[CHANGED]**: an existing piece rebuilt for scale (plan Step 1)
- **[NEW]**: a piece that does not exist yet (plan Steps 2 and 3)

The five stages are shown in the order a person meets them: set up a library, index it, ask a question, keep it fresh, and look after it over time.

---

## 1. Setting up a library and checking capacity

Before anything heavy runs, Docket looks at the folders and tells the person what it will cost.

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#16A34A','primaryTextColor':'#111827','lineColor':'#6B7280','actorBkg':'#F3F4F6','actorBorder':'#16A34A','actorTextColor':'#111827','noteBkgColor':'#ECFDF5','noteBorderColor':'#16A34A','noteTextColor':'#111827','signalColor':'#6B7280','signalTextColor':'#111827','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
sequenceDiagram
    autonumber
    actor You
    participant App as Docket app
    participant Svc as Background service
    participant Wkr as Worker
    participant Lib as Library stores

    You->>App: Choose folders to index
    App->>Svc: Register source
    Svc->>Wkr: Take inventory (names, sizes, types, hashes only)
    Wkr-->>Svc: Counts by type, total size, exact duplicates
    Svc->>Svc: Estimate time and disk from measured speeds [NEW]
    Svc->>Svc: Flag unsupported formats and junk folders [CHANGED]
    Svc-->>App: Preview with file count, size, ETA, disk needed, skipped items
    App-->>You: Show preview and ask for consent
    Note over You,App: Nothing is read in depth until the person approves
    You->>App: Approve
    App->>Svc: Start indexing
    Svc->>Lib: Save source and consent record
```

**What changes:** today the preview is a simple scan with per-type time guesses. The new one uses speeds measured on this machine, reports disk needed, and names the formats it will skip instead of ignoring them silently.

---

## 2. Tiered indexing: searchable fast, complete later

The goal is that the library is usable within minutes, then gets deeper in the background.

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#16A34A','primaryTextColor':'#111827','lineColor':'#6B7280','actorBkg':'#F3F4F6','actorBorder':'#16A34A','actorTextColor':'#111827','noteBkgColor':'#ECFDF5','noteBorderColor':'#16A34A','noteTextColor':'#111827','signalColor':'#6B7280','signalTextColor':'#111827','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
sequenceDiagram
    autonumber
    participant Sch as Indexing scheduler
    participant Fast as Fast text reader
    participant Pool as Parser pool
    participant Emb as Embedder
    participant Txt as Text search and database
    participant Vec as Vector index
    participant Doc as Document layer

    Sch->>Sch: Walk folders and resume from last checkpoint [CHANGED]
    Sch->>Sch: Skip identical content already indexed, group version families [NEW]
    Note over Sch,Txt: Tier 1 - searchable within minutes
    Sch->>Fast: Read text from digital PDFs, Office files and plain text [NEW]
    Fast->>Txt: Save file record, text and keyword index
    Txt-->>Sch: Files are now searchable by words and names
    Note over Sch,Doc: Tier 2 - deeper, in priority order (recent and active folders first)
    Sch->>Pool: Parse with layout, tables and OCR only where needed [CHANGED]
    Note right of Pool: Several files in parallel, with a time limit and size cap per file
    Pool-->>Sch: Structured text, tables, page numbers
    Sch->>Sch: Split into chunks with title and heading context
    Sch->>Emb: Send chunks in batches
    Emb->>Vec: Save vectors
    Sch->>Doc: Build a record per document: type, title, parties, dates, summary [NEW]
    Doc->>Txt: Save extracted fields and spreadsheet tables with citations [NEW]
    Sch->>Vec: Build or refresh the fast search index and compact old data [CHANGED]
    Sch->>Txt: Save progress checkpoint [NEW]
    alt A file fails or times out
        Sch->>Txt: Record the reason and carry on with the next file
    end
    Note over Sch,Emb: A question pauses indexing at the next batch and indexing resumes afterwards
```

**What changes:** today ingestion handles one file at a time, every PDF takes the full layout pipeline, and a file is searchable only after it is fully embedded. There is no checkpoint, time limit or size cap. The new flow makes text searchable first, parses in parallel, and can resume.

---

## 3. Asking a question (the heart of the system)

A fixed pipeline, not a free-roaming agent. Each extra step is bounded.

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#16A34A','primaryTextColor':'#111827','lineColor':'#6B7280','actorBkg':'#F3F4F6','actorBorder':'#16A34A','actorTextColor':'#111827','noteBkgColor':'#ECFDF5','noteBorderColor':'#16A34A','noteTextColor':'#111827','signalColor':'#6B7280','signalTextColor':'#111827','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
sequenceDiagram
    autonumber
    actor You
    participant App as Docket app
    participant Svc as Background service
    participant Q as Question engine
    participant Doc as Document layer
    participant Srch as Text and vector search
    participant Fld as Fields and tables
    participant Rr as Reranker
    participant LLM as Answer model

    You->>App: Ask a question
    App->>Svc: Send question and ask for a streamed reply
    Svc->>Svc: Pause background indexing
    Svc->>Q: Question
    Q->>Q: Understand scope (file, folder, period), follow-ups and question type
    opt Question asks for a stored value, count or list [NEW]
        Q->>Fld: Look up extracted fields or table
        Fld-->>Q: Values with their citations
    end
    Q->>Doc: Pick the most likely documents [NEW]
    Doc-->>Q: Short list of documents
    Q->>Srch: Keyword and vector search inside those documents [CHANGED]
    Note right of Srch: Only current, permitted versions. Fast index, no giant filter
    Srch-->>Q: Wide pool of candidates (30 per method)
    Q->>Q: Fetch passages for IDs and clauses named in the evidence
    Q->>Rr: Rerank the pool [NEW]
    Rr-->>Q: Best 12 passages
    loop Up to two extra rounds for multi-step questions [NEW]
        Q->>Q: Find the next fact or entity still missing
        Q->>Srch: Search for it
        Srch-->>Q: More evidence
    end
    Q->>Q: Do arithmetic in code, not in the model [NEW]
    Q->>LLM: Question plus numbered evidence
    LLM-->>Q: Draft answer with citations
    Q->>Q: Repair citation format and check every citation is real evidence
    alt Evidence is enough
        Q-->>Svc: Answer with citations
    else Evidence is partial [CHANGED]
        Q-->>Svc: Best partial answer, clearly marked, with what is missing
    else No evidence
        Q-->>Svc: I don't know based on the available evidence
    end
    Svc-->>App: Stream the answer as it is written [NEW]
    App-->>You: Answer with clickable citations
    Svc->>Svc: Resume background indexing
```

**What changes:** today the question goes straight to one search over all chunks, takes the top 12 and asks the model, with no document routing, no reranker, no multi-step search and no streaming. Weak evidence usually ends in "I don't know".

---

## 4. Staying fresh: changes, connectors and deletion

Folders, mailboxes and removals all feed the same indexing flow. Connectors only read.

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#16A34A','primaryTextColor':'#111827','lineColor':'#6B7280','actorBkg':'#F3F4F6','actorBorder':'#16A34A','actorTextColor':'#111827','noteBkgColor':'#ECFDF5','noteBorderColor':'#16A34A','noteTextColor':'#111827','signalColor':'#6B7280','signalTextColor':'#111827','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
sequenceDiagram
    autonumber
    participant Dsk as Folders on disk
    participant Gm as Mail connector
    participant Wch as Change watcher
    participant Sch as Indexing scheduler
    participant Lib as Library stores
    actor You

    Dsk->>Wch: File added, changed or removed
    Wch->>Sch: Queue the change after a short quiet period
    Gm->>Gm: Read new mail only, never send, delete or mark as read
    Gm->>Dsk: Save mail as local files
    Dsk->>Wch: New mail files appear
    Sch->>Lib: Index new and changed files (see stage 2)
    opt A file was changed [CHANGED]
        Sch->>Lib: Mark the old version superseded and link the new one in its family
    end
    opt A file or mail was deleted
        Sch->>Lib: Remove it from search at once and keep a recovery period
        Sch->>Lib: Purge text, vectors and stored copies when the period ends
    end
    You->>Sch: Disconnect a source or remove a folder
    Sch->>Lib: Exclude its content from every answer immediately
    Note over Lib: Deleted, superseded and disconnected content never appears in answers
```

---

## 5. Looking after a big library over time

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#16A34A','primaryTextColor':'#111827','lineColor':'#6B7280','actorBkg':'#F3F4F6','actorBorder':'#16A34A','actorTextColor':'#111827','noteBkgColor':'#ECFDF5','noteBorderColor':'#16A34A','noteTextColor':'#111827','signalColor':'#6B7280','signalTextColor':'#111827','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
sequenceDiagram
    autonumber
    participant Svc as Background service
    participant Lib as Library stores
    participant Bk as Backup
    participant Dr as Health check
    actor You

    Svc->>Lib: Compact the search index and clear old data when idle [CHANGED]
    Svc->>Bk: Back up changes only, without blocking indexing [CHANGED]
    Bk-->>Svc: Backup verified
    You->>Dr: Run the health check
    Dr->>Lib: Check index state, disk use and failed files
    Dr-->>You: Report with fixes, for example disk nearly full or files skipped
    You->>Svc: Upgrade Docket
    Svc->>Bk: Take a fresh backup first
    Svc->>Lib: Apply database changes after a rehearsal on a copy
    opt The embedding model changes [CHANGED]
        Svc->>Lib: Re-embed in the background, resumable, old index serves until done
    end
```

---

## What each stage needs, in plan order

| Stage | Plan step | Built today? |
| --- | --- | --- |
| Fast index, eligibility without giant filter, compaction | Step 1 | In progress on the `scale-step1` branch |
| Parallel ingestion, checkpoints, tiers, duplicate skipping, storage changes | Step 1 | Not started |
| Document records, routing, extracted fields, version families | Step 2 | Not started |
| Reranker, multi-step search, arithmetic in code, partial answers | Step 3 | Not started |
| Capacity preview, hardware tiers, safe upgrades | Step 4 | Partly (preview, backup, doctor exist) |
| Streaming answers in the desktop app | Step 5 | Not started |
