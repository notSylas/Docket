# Deployment guide

Docket 0.11.0-experimental. One machine, one user, run from a source checkout. No installer, system service, autostart or
root access.

## Requirements

| Need | Version used | For |
|---|---|---|
| Linux desktop with PipeWire/PulseAudio | kernel 6.8 | everything |
| Rust toolchain | cargo 1.98.1 | building; `--offline` from vendored or cached crates |
| Python | 3.12.3 | document worker (`research/external-tech-eval/.venv`) |
| Ollama with `qwen3:14b`, `qwen3-embedding:0.6b` | 0.32.15 | default model, search, memory by meaning |
| `app/browser/.venv`, bubblewrap | | `--demo` browser |
| `app/visual/vendor` (Xvfb), `backend/.venv` (RapidOCR) | | `--demo` pictures and record viewer |
| `llama-server`, Qwen4 weights and projector (36 GB) | | `--qwen4` only, experimental |
| `voice-rd/runtime` built, `voice-rd/models`, `voice-rd/.venv-kivon` | | voice |
| A running Secret Service, system `secretstorage` | | `--encrypt` |

The environments and models are not in git. A fresh checkout does not run until they are present; `app/docket.sh diagnose`
lists what is missing. This has only been run on the development machine.

## Commands

```sh
app/docket.sh diagnose
app/docket.sh start
app/docket.sh status
app/docket.sh chat
app/docket.sh voice
app/docket.sh audio
app/docket.sh stop
app/docket.sh version
```

| Option of `start` | Effect |
|---|---|
| (none) | conversation, your imported documents, memory, reminders. Data in `~/docket-product` |
| `--demo` | made-up mail, portal, workspace and test applications; changes on, each needing approval. Data in `~/docket-demo` |
| `--encrypt` | seal records with a keyring key; stays on for that folder |
| `--qwen4` | experimental model instead of qwen3:14b |
| `--data DIR` | another data folder; it must be new, empty or already made by Docket |
| `--no-app` | service only |

Closing the window stops what `start` started. `stop` needs the same `--data` (or `--demo`) as `start`.

## Configuration

Settings are command options. These environment variables also apply:

| Variable | Meaning |
|---|---|
| `QWEN4_DIR`, `LLAMA_SERVER` | where the experimental model and server are |
| `KERNEL_SEMANTIC=off` | memory matched by words only |
| `KERNEL_KEY_CMD` | another command that prints the 64-hex-digit key |
| `KERNEL_CAP` | refuse generations beyond this number (evaluation) |

## Rollback and removal

- Code: M11 is committed locally in its own worktree. The previous state is the M10 checkpoint branch `feat/m10-mnemosyne`.
- Data: M11 adds no required migration. `--encrypt` rewrites records in place; take a backup first. An encrypted folder cannot
  be read by the M10 build.
- Removal: see "Removing everything" in `MEMORY_PRIVACY.md`, then delete the checkout.

## Trying a real folder (needs your decision first)

Docket reads only a folder it made itself, so your own files are never granted in place.

1. `app/kernel.sh start --data ~/docket-trial --workspace`, then stop. This creates `~/docket-trial/workspace`.
2. Copy a few non-sensitive files into it.
3. Start again with the same command. Without `--actions` it is read-only.

## Trying real Gmail (needs your decision first)

Nothing has connected to Gmail. The steps, for a dedicated test account with made-up mail, are in section 16 of
`research/m4/REPORT.md`: create a Desktop OAuth client with only `gmail.readonly`, keep its file outside the repository and
data folder, start with `app/kernel.sh up --data ~/docket-gmail-test --gmail-client FILE --gmail-account ADDRESS`, and press
Connect yourself. `gmail.readonly` is a restricted scope: giving Docket to other people would need Google's verification.
Tokens are held in memory only, so each start needs a new consent. `app/docket.sh` deliberately has no Gmail option.
