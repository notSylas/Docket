# IPC contract

Types are in `app/kivon-ui/src/ipc/contract.ts`. Every string crossing is treated as untrusted text.

| Command | Daemon route |
|---|---|
| `status` | `GET /v1/kernel/about`, `GET /v1/status` |
| `conversations`, `conversation_new`, `conversation_delete` | `/v1/kernel/conversations[/{id}]` |
| `conversation_open` | `POST …/{id}/select`, `GET …/{id}` |
| `ask` (events on a channel) | `POST /v1/kernel/turns`, `stream: true` |
| `cancel` | `POST /v1/kernel/cancel` |
| `evidence` | `POST /v1/evidence/get` |
| `documents` | `GET /v1/documents` |
| `activity` | `GET /v1/kernel/memory`, `/work`, `/actions` |
| `work_cancel`, `notice_dismiss` | the matching `POST` |
| `action_reject` | `POST /v1/kernel/actions/{id}/reject` |
| `action_review` | reads the action, shows the dialog, sends the decision on the private channel |
| `consent_review` | the same for a memory or schedule proposal (`consent` or `decline` on the channel) |
| `consent_discard` | `POST /v1/kernel/memory/reject/{id}` |

Events: `turn_accepted`, `resolving`, `proposal`, `action_started`, `action_finished`, `phase`, then exactly one `result`
or `error`.

Limits: ids are at most 128 characters from `A-Z a-z 0-9 - _ . :` with no `..`; a request is at most 8,000 characters and
50 documents. There is no `approve` or `consent` command. Turns carry `channel: "webview"`. The window uses the daemon's `local` session, as egui does.
