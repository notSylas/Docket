# Architecture overview

Docket runs on one machine. A trusted Rust service holds the records and decides what may happen; the windows and the terminal client only talk to it over a Unix socket; model output is text that the service checks, never a command.

## Components

```mermaid
flowchart TD
  UI["apps/desktop<br/>Tauri + React"] --> D
  EGUI["apps/desktop-legacy<br/>egui"] --> D
  CLI["apps/cli<br/>terminal client"] --> D
  VOICE["services/voice<br/>runtime + KIVON gateway"] --> D
  D["crates/docketd<br/>trusted service: sessions, approvals,<br/>memory, schedule, records"]
  D --> DW["services/document-worker<br/>ingest, retrieval, answers"]
  D --> BW["services/browser-worker<br/>sandboxed browser"]
  D --> VW["services/visual-worker<br/>private display, OCR"]
  D --> WA["services/workspace-apps<br/>sandboxed viewers"]
  D --> M["model: Ollama, or Qwen4 through<br/>services/inference"]
  DW --> M
  classDef trusted fill:#16A34A,color:#fff,stroke:#16A34A
  class D trusted
```

| Component | Kind | Entry point | Depends on |
|---|---|---|---|
| `crates/docketd` | Active application | `src/main.rs` | `docket-proto`, the workers |
| `crates/docket-proto` | Shared Rust crate | library | none of ours |
| `apps/desktop` | Active application | `src-tauri/src/main.rs`, `src/main.tsx` | `docket-proto` |
| `apps/desktop-legacy` | Active application (fallback) | `src/main.rs` | `docket-proto` |
| `apps/cli` | Active application | `chat.py` | the service socket |
| `services/document-worker` | Active Python service and the `docket` command | `docket.interfaces.worker`, `docket.interfaces.cli.main` | Ollama |
| `services/browser-worker` | Active Python service | `sandbox.sh` then `worker.py` | Playwright, bubblewrap |
| `services/visual-worker` | Active Python service | `desk.sh`, `ocr.sh` | Xvfb, RapidOCR, bubblewrap |
| `services/workspace-apps` | Sandboxed test applications | `viewer.py`, `table.py` | system Python |
| `services/inference` | Model-server launcher and counting gate | `qwen4.sh` | llama.cpp |
| `services/voice` | Voice runtime (Rust) and gateway (Python) | `runtime/`, `kivon/` | `docket-proto`, speech models |
| `tooling/alpha` | Counted document worker and model-call ledger | `worker.py`, `ledger.py` | document worker |

Memory, scheduling, approvals and the isolated application environment are modules of `docketd` (`src/kernel/`), not separate processes or crates. They share the service's records and locking, so splitting them would add an interface without removing a dependency.

## What each way of running needs

| You run | Components |
|---|---|
| egui desktop | `docketd`, `docket-proto`, `desktop-legacy`, `document-worker`, `tooling/alpha`, `config/`, a model |
| Tauri desktop | the same with `apps/desktop` in place of `desktop-legacy` (Node, WebKitGTK) |
| `--demo` | adds the browser, visual and workspace workers and `tests/fixtures/` |
| `--qwen4` | adds `services/inference`, llama.cpp and the Qwen4 files; Ollama still does embeddings |
| voice | adds `services/voice` with its own environments and models |
| `docket` command on your own library | `document-worker` and Ollama only |

## Security boundaries

- **Approvals.** A change is carried out only after a confirmation the model and the web page cannot produce: a native dialog opened over a channel the service hands to the window it started. Typed "yes" in the web window is refused. See `crates/docketd/src/kernel/approver.rs` and `apps/desktop/src-tauri/src/approval.rs`.
- **Web window.** A strict content security policy and an explicit list of commands (`apps/desktop/src-tauri/capabilities/main.json`). No shell and no file-system access.
- **Workers.** Browser, visual and workspace workers run under bubblewrap with no view of the home folder. The browser is limited to the bundled fixture site.
- **Real data.** Launchers refuse the real library (`~/.local/share/docket`) and any non-empty folder they did not mark.
- **Models.** Loopback only. Calls made through the launchers are counted in a ledger and can be capped with `ALPHA_GEN_CAP`.
