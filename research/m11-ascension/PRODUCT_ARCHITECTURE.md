# Product architecture

One trusted service decides; the model only proposes.

```mermaid
flowchart TD
    U["Founder"] --> D["Desktop (egui)"]
    U --> V["Voice companion"]
    U --> T["Terminal chat"]
    D --> K
    V --> K
    T --> K
    subgraph K["docketd kernel: ownership, approvals, records, reminders"]
        R["Request resolution"] --> C["Capability checks"]
        C --> A["Approval for every change"]
    end
    K <--> M["Local model: qwen3:14b, or experimental Qwen4"]
    K <--> E["Local embedding model"]
    K --> W["Document worker: library and grounded answers"]
    K --> S["Sandboxed fixtures: browser, workspace, test apps, mail"]
    K --> F["Private record files (optionally sealed)"]
```

| Part | Location | Role |
|---|---|---|
| Kernel | `app/docketd/src/kernel/` | the only component that authorizes, executes and writes records |
| Desktop | `app/docket-app` | views and the approval window; holds no authority of its own |
| Protocol and client | `app/docket-proto` | Unix-socket HTTP |
| Voice | `voice-rd/runtime` | capture, wake, VAD, echo cancel, recognition, speech; a client like the others |
| Worker | `backend/` | document ingestion, retrieval, grounded answers |
| Launcher | `app/docket.sh` | start, stop, status, diagnose, chat, voice |

## Changes made in M11

No new agent framework, router or database.

- `vault.rs`: optional AES-256-GCM sealing of record files.
- `embed.rs` and `memory.rs`: meaning-based suggestions from saved memory, held in memory only.
- `style.rs`: typed preferences (units, length, plain wording, bullets); the current request overrides them.
- `about.rs` and the Home view: what is switched on, taken from the running service.
- Forgetting narrowed to the lines that quote an entry, and extended to reminders that quote it.
- Weekly report: a scheduled read-only check that drafts a workspace report and waits for desktop approval.
- `app/docket.sh`: one launcher.

## Boundaries

Processes running as the same user are inside the trust boundary. Approvals come only from the window the service itself
starts (a test mode used by evaluations lets any local process approve, and says so at start).
