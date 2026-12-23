# Model server configuration (local and remote)

Docket never contains a language model. It talks to a **model server** that you run. The default, and the only setting that keeps
everything on this machine, is a local Ollama.

## Local (default)
1. Install Ollama and start it (it listens on `http://127.0.0.1:11434`).
2. Pull the two models Docket is configured for (about 10 GB in total, downloaded by you, under their own licences):
   `ollama pull qwen3:14b` and `ollama pull qwen3-embedding:0.6b`
3. `docket doctor` reports whether the server answers and whether both models are installed.

Another model is a setting, not a code change: `DOCKET_GEN_MODEL` (answers) and `DOCKET_EMBED_MODEL` (search). Changing the embedding
model needs `docket reindex`; `doctor` blocks while the index and the configured embedding model disagree.

## A model server on another port or another local program
`OLLAMA_HOST=http://127.0.0.1:PORT` (or `DOCKET_INFERENCE_HOST`). Use `DOCKET_INFERENCE_PROVIDER=openai_compatible` for a local
OpenAI-compatible server (llama.cpp `llama-server`, vLLM, LM Studio, Jan): Docket then uses its `/v1/chat/completions` and `/v1/models`.

## Remote inference (leaves this machine: off unless you ask)
A host that is not this machine is **refused** unless you set `DOCKET_ALLOW_REMOTE_INFERENCE=true`. Doing so sends your questions, the
retrieved passages of your documents and the text to be embedded to that host. `docket doctor` then prints a standing warning.
- Token: put the name of an environment variable in `DOCKET_INFERENCE_AUTH_ENV` (the token itself is never a setting) or a token file
  in `DOCKET_INFERENCE_AUTH_FILE` (mode 600). Prefer `https`; a token over plain `http` is flagged.
- Everything else (documents, index, conversations, memory) stays local; only inference requests go out.

## Limits to know
The desktop's agent kernel (the planner behind the Renaissance window) connects to its model on a **loopback address only**
(`DOCKET_KERNEL_MODEL_ADDR`, derived from a local `OLLAMA_HOST`). Remote inference therefore applies to the document worker
(imports, retrieval, answers from `docket query`), not to the kernel planner; a remote `OLLAMA_HOST` leaves the kernel on 127.0.0.1:11434.

## Where the settings are read
The launchers (`docket-desktop`, `docket-daemon`, `docket`) pass your environment through; they set a default only for
`OLLAMA_HOST` (local). `docket config` prints the effective configuration, where each value came from, and findings.
Run it with the same environment as the service to see what the service sees.

## What the start-up check covers
`docket doctor` (and the short form the desktop runs at start, `docket doctor --brief`) checks: data folder and disk space, the
model server and its address (local or flagged remote), required models, index and database state, the Python environment and
required packages, the document-analysis models, LibreOffice (optional), the desktop window libraries, audio devices (voice only)
and the voice runtime (optional). BLOCK means it cannot work; WARN means a feature is limited; every WARN and BLOCK carries a fix.
