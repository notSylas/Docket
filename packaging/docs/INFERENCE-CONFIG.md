# Model server configuration (local and remote)

Docket never contains a language model. It talks to a **model server** that you run. The default, and the only setting that keeps
everything on this machine, is a local Ollama.

## Local (default)
1. Install Ollama and start it (it listens on `http://127.0.0.1:11434`).
2. Pull the two models Docket is configured for (about 7 GB in total, downloaded by you, under their own licences):
   `ollama pull qwen3.5:9b-q4_K_M` and `ollama pull qwen3-embedding:0.6b`
3. `docket doctor` reports whether the server answers and whether both models are installed.

Another model is a setting, not a code change: `DOCKET_GEN_MODEL` (answers) and `DOCKET_EMBED_MODEL` (search). Changing the embedding
model needs `docket reindex`; `doctor` blocks while the index and the configured embedding model disagree.

## Choosing the model and reasoning
In the desktop's Settings pick one of the installed models and a reasoning level, or run `docket-provider set-model gen NAME` and
`docket-provider set-reasoning auto|off|low|medium|high`. Both are saved in `<config>/docket/provider.env` (`KEY=VALUE` lines, parsed
and never executed; `DOCKET_CONFIG_FILE` names another file) and apply when the service next starts. A non-empty variable in the
environment wins over the file. One model answers documents and plans the conversation; `DOCKET_KERNEL_MODEL` can override the
planner. Capabilities come from the server: the `gpt-oss` family takes a level and cannot be switched off; other reasoning models
are on (any level) or off (`auto`, `off`). Voice's direct Ollama answerer reads the same model and reasoning settings; `--llm NAME`
overrides its model. With `DOCKET_ISOLATED=1`, only an explicitly named `DOCKET_CONFIG_FILE` is read or written.

## A model server on another port or another local program
`OLLAMA_HOST=http://127.0.0.1:PORT` (or `DOCKET_INFERENCE_HOST`). Use `DOCKET_INFERENCE_PROVIDER=openai_compatible` for a local
OpenAI-compatible server (llama.cpp `llama-server`, vLLM, LM Studio, Jan): Docket then uses its `/v1/chat/completions` and `/v1/models`.

## Remote inference (leaves this machine: off unless you ask)
A host that is not this machine is **refused** unless you set `DOCKET_ALLOW_REMOTE_INFERENCE=true`. Doing so sends your questions, the
retrieved passages of your documents and the text to be embedded to that host. `docket doctor` then prints a standing warning.
- Token: put the name of an environment variable in `DOCKET_INFERENCE_AUTH_ENV` (the token itself is never a setting) or a token file
  in `DOCKET_INFERENCE_AUTH_FILE` (mode 600). Prefer `https`; a token over plain `http` is flagged.
- Everything else (documents, index, conversations, memory) stays local; only inference requests go out.

## The conversation planner has its own opt-in
The planner behind the Renaissance window sees conversation, memory and mail text. It uses a remote server only when
`DOCKET_ALLOW_REMOTE_PLANNER=true` **and** `DOCKET_ALLOW_REMOTE_INFERENCE=true`. Without both it stays on this machine
(`127.0.0.1:11434`) and needs a local Ollama. Memory embeddings always stay local. A remote `http` address additionally needs
`DOCKET_ALLOW_INSECURE_REMOTE_INFERENCE=true`; the service's document query path speaks Ollama only.

## Where the settings are read
The launchers (`docket-desktop`, `docket-daemon`, `docket`) pass your environment through and add what the settings file
says for anything you have not set. A source checkout (`./docket start`) takes `--ollama`, `--model`, `--embed-model` and
`--allow-remote`; see `docs/development/CONFIGURATION.md`. `docket config` prints the effective configuration, where each value came from, and findings.
Run it with the same environment as the service to see what the service sees.

## What the start-up check covers
`docket doctor` (and the short form the desktop runs at start, `docket doctor --brief`) checks: data folder and disk space, the
model server and its address (local or flagged remote), required models, index and database state, the Python environment and
required packages, the document-analysis models, LibreOffice (optional), the desktop window libraries, audio devices (voice only)
and the voice runtime (optional). BLOCK means it cannot work; WARN means a feature is limited; every WARN and BLOCK carries a fix.
