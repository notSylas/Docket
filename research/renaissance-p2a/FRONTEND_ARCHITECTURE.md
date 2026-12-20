# Frontend architecture

```mermaid
flowchart TD
  P["React page (bundled, no network)"] -->|14 named commands| R["Window process (Rust)"]
  R -->|fixed routes, Unix socket| D["docketd: kernel, records, tasks"]
  R -->|private channel, approve only here| D
  R --> G["Native confirmation dialog"]
  D --> W["Python document worker"]
  D --> M["Local model server"]
```

The daemon stays authoritative. The page holds only what it is showing.

| Part | Where | Role |
|---|---|---|
| Stylesheet | `app/kivon-ui/src/theme/reference.css` | copied unchanged from the approved design; `app.css` holds additions |
| State | `src/state/store.ts` | one pure reducer; no state library |
| Components | `src/components/` | ApplicationShell, KivonPresence, VoiceOrb, FloatingDock, ConversationComposer, ConversationWorkspace, EvidencePanel, ActivityDrawer, ActionPreview, SecureConfirmationBridge, SettingsPanel, LibraryPanel, RecoveryState |
| Adapter | `src-tauri/src/daemon.rs`, `main.rs` | validates ids and sizes, calls fixed routes |
| Confirmation | `src-tauri/src/approval.rs`, `dialog.rs` | holds the approval channel; page cannot reach it |

**Orb.** The design's SVG ribbons with CSS motion, plus a canvas for rings and waves at 30 frames a second when idle. It
stops in the background, draws once per state under reduced motion, and lowers itself if frames are slow. No shaders.
States: standby, listening, thinking, speaking, interrupted, unavailable. Thinking, interrupted and unavailable follow real
events. Listening and speaking are only driven by a test event, because voice is not connected.

**Launch.** `docket.sh --ui web` builds the page and window offline; the daemon then starts the window itself, which is how
it receives the approval channel. egui stays the default.
