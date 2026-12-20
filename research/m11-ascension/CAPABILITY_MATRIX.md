# Capability matrix

Verification: **D** deterministic tests, **R** real model (Qwen4), **G** screenshot, **S** synthetic audio. Nothing is
physically tested. "Default" means `app/docket.sh start` with no options.

| Capability | Default | Data | Needs | Verified | Main limitation |
|---|---|---|---|---|---|
| Conversation | on | yours | Ollama | D R (Qwen4 only) | can state wrong things confidently |
| Ask your documents | on | yours | worker, embeddings | D R | calculations may not be completed |
| Memory with agreement | on | yours | — | D R S | correction and forgetting depend on wording |
| Memory by meaning | on | yours | embeddings | D R | 2/10 unrelated suggestions |
| Preferences | on | yours | — | D R | units, length, plainness, bullets only |
| Reminders and watches | on | yours | running service | D S | several natural phrasings not understood |
| Weekly report | `--demo` | test | workspace | D R | writes only after approval |
| Workspace files | `--demo` | test (or copies you add) | — | D R | own folders cannot be granted |
| Browser and portal | `--demo` | test only | bubblewrap, browser env | D R | not your browser, no network |
| Record viewer, pictures | `--demo` | test only | Xvfb, OCR or Qwen4 projector | D R | returning to a record can fail |
| Mail | `--demo` | simulated | — | D R | "write back" may only draft |
| Gmail read only | off (`kernel.sh`) | real | OAuth client | D (mocked) | never connected |
| Changes with approval | `--demo` | test only | approval window | D R | — |
| Voice | opt-in | yours | speech models | D S | no human test; talk-over off |
| Sealed records | `--encrypt` | yours | keyring | D, throwaway keyring | library not sealed |
| Desktop Home and views | on | — | — | D G | see `UI_UX_REVIEW.md` |

Not available: shell commands, your folders, desktop control, ordinary browser, real sending, purchases, payments, anything
while Docket is closed.
