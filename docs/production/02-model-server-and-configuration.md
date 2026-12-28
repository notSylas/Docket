# Model server and configuration (production, on-prem)

Written 2026-12-28 from branch `rust-app`. Audience: whoever deploys Docket on another machine later (person or coding agent).

**Labels used in this document**
- **Verified**: read in this repository's code, or in the vendor's official documentation (URL given). Nothing here was executed: no builds, tests, model calls or server changes were made while writing it.
- **Proposed**: a recommended setup that follows from the code and the docs but has not been run.
- **Unverified**: an estimate, or behaviour nobody has checked.

Line numbers are for the tree as of this date. Search for the function name if they have moved.

## 0. Read this first

| # | Fact | Label |
|---|---|---|
| 1 | The Docket **client** (service, launchers, desktop) is Linux only today. It uses Unix sockets (`agent/daemon/src/socket.rs`), bash launchers and `/proc`, and there is no Windows code path. Windows and macOS can host the **model server**; running Docket itself there needs porting work. | Verified (code); macOS client build: Unverified |
| 2 | The default query path (`DOCKET_QUERY_EXECUTION=rust`), the chat planner and memory search speak **only Ollama**. `openai_compatible` works only in the Python worker. | Verified |
| 3 | **Memory search embeddings always go to a model server on the client machine** (`127.0.0.1:11434` by default). With a remote server and no local Ollama, memory falls back to word matching. | Verified |
| 4 | With a remote server, the **chat planner silently stays on the client's `127.0.0.1:11434`** unless `DOCKET_ALLOW_REMOTE_PLANNER=true` is also set. | Verified |
| 5 | A private CA is **not** read from the OS trust store by the Rust service. `SSL_CERT_FILE` must be set in the process environment, and it is not a `provider.env` key. | Verified |
| 6 | Docket decides "local" by the **host address only**. A local Ollama asked to run a `:cloud` model would send text off the machine. Set `OLLAMA_NO_CLOUD=1` on every Ollama server. | Verified |
| 7 | The model installer inventory is stale: `docket models install --profile core` pulls `qwen3:14b`, while the default answer model is `qwen3.5:9b-q4_K_M`. Pull models with `ollama pull` instead. | Verified (`inference/models/inventory_data.py:659`, `manager.py:523`) |
| 8 | The Rust path checks the embedding model's **name and vector size**, not its digest. Re-pulling an updated embedding tag can silently mix vector spaces. | Verified |
| 9 | `OLLAMA_HOST=0.0.0.0...` in a client's environment makes Docket refuse it as "not this machine". Put bind addresses in the Ollama **service** configuration, never in a user's shell on a machine that also runs Docket. | Verified (`inference/mod.rs` `is_loopback_host`) |

## 1. How Docket chooses and talks to the model server

### 1.1 Who calls the model server

```mermaid
flowchart TD
  UI["Desktop, chat or voice"]:::card --> SVC["Docket service (Rust, per user)"]:::card
  SVC --> Q["Document questions and imports"]:::card
  SVC --> P["Conversation planner"]:::card
  SVC --> M["Memory search"]:::card
  SVC --> W["Python worker (on demand)"]:::card
  Q --> CFG["Configured model server"]:::card
  W --> CFG
  P --> PD{"Remote server and planner opt-in?"}:::card
  PD -->|"yes, or server is local"| CFG
  PD -->|"no"| LOC["Ollama on this machine"]:::card
  M --> LOC
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
```

| Caller | Ollama endpoints | Server used | Token/TLS |
|---|---|---|---|
| Rust document questions (`query/model.rs`) | `/api/chat`, `/api/embed`, `/api/show` | configured | yes |
| Rust imports (`imports.rs:410-430`, `778-830`) | `/api/embed` | configured | yes |
| Model list and health (`models_api.rs`, `health.rs:193-270`) | `/api/tags`, `/api/show` | configured | yes |
| Kernel planner (`kernel/mod.rs:137-172`) | `/api/chat`, `/api/show` | see 1.3 | yes when it uses the configured server |
| Memory search (`kernel/embed.rs`) | `/api/embed` | **loopback only** | **none** |
| Python worker (`inference/providers/gateway.py`) | `/api/generate`, `/api/chat` (agent), `/api/embed`, `/api/tags`, `/api/show` | configured | yes |
| `docket doctor` (`operations/doctor.py:135-190`) | `/api/tags` | configured | yes |

All **Verified**.

### 1.2 Endpoint rule (Rust, `agent/daemon/src/inference/mod.rs`) - Verified

Address, first non-blank wins (`from_vars`, lines 230-252):

1. `DOCKET_QUERY_MODEL_ADDR` (loopback `ip:port` only; native document path only; ignored by the planner)
2. `DOCKET_INFERENCE_HOST`
3. `OLLAMA_HOST`
4. `DOCKET_KERNEL_MODEL_ADDR`
5. `http://127.0.0.1:11434`

Accepted forms (`parse`, lines 120-190): `host`, `host:port`, `http://host:port`, `https://host/prefix`. Without a scheme the port is 11434; with one it is 80 or 443. A trailing `/v1` is removed. A path prefix is kept. Credentials, `?`, `#` and spaces are refused.

Policy:

| Case | Requirement |
|---|---|
| Loopback (`127.0.0.0/8`, `::1`, `localhost`, `*.localhost`) | none. `localhost` is never looked up in DNS |
| Any other host | `DOCKET_ALLOW_REMOTE_INFERENCE=true` |
| Remote over plain `http` | also `DOCKET_ALLOW_INSECURE_REMOTE_INFERENCE=true`; a token is **never** sent this way |
| `https` | certificate verified against built-in public roots, or **only** the file named by `SSL_CERT_FILE` (it replaces the built-in roots). Nothing disables verification |

Transport (`inference/transport.rs`): HTTP/1.1, one connection per request, no redirects, **no proxy**. After 3 refused connections in a row the server is left alone for 5 seconds. A bearer token is read at each request, so a token file can be rotated without restarting.

`DOCKET_INFERENCE_PROVIDER` other than `ollama` is refused on this path (lines 243-246). The `Backend` trait in `inference/backend.rs` has one implementation, `Ollama`. Adding another server kind means implementing that trait; embeddings are not part of it yet.

### 1.3 The planner's rule (`planner_server`, `kernel/mod.rs:137-172`) - Verified

1. `DOCKET_KERNEL_MODEL_ADDR` if set: must be loopback `ip:port`, otherwise the service refuses to start.
2. Else the configured endpoint from 1.2:
   - plain loopback `http`: used directly;
   - loopback with TLS, prefix or token: used;
   - remote: used **only** with `DOCKET_ALLOW_REMOTE_PLANNER=true` (plus the remote opt-ins);
   - remote without that, or an endpoint the policy refuses (including `openai_compatible`): **`127.0.0.1:11434`**, with no error.

The planner sees conversation, memory and mail text, which is why it has its own opt-in.

### 1.4 Python worker rule (`inference/providers/provider.py`) - Verified

`DOCKET_INFERENCE_HOST` (environment or settings file), else `OLLAMA_HOST`, else `127.0.0.1:11434`. Same opt-ins. Two kinds: `ollama` and `openai_compatible`.

Differences from the Rust path that matter in production:

| Behaviour | Rust service | Python worker, `ollama` kind | Python worker, `openai_compatible` |
|---|---|---|---|
| Honours `HTTPS_PROXY`/`NO_PROXY` | no | **yes** (the `ollama` 0.6.2 client leaves httpx `trust_env` on) | no |
| Follows redirects | no | **yes** (the client default is `follow_redirects=True`) | no |
| Honours `SSL_CERT_FILE` | yes | yes (httpx 0.28.1) | **no** (`trust_env=False`) |
| Sends `OLLAMA_API_KEY` if set and no other token | no | **yes** | no |
| Timeout | 240 s answer, 120 s planner | 600 s read, 10 s connect | 600 s |

Consequences (Proposed): on clients never set `OLLAMA_API_KEY`; set `NO_PROXY` to include the model server name; make sure the reverse proxy never issues redirects.

### 1.5 Models and request shape - Verified

| Setting | Default | Source |
|---|---|---|
| Answer and planner model | `qwen3.5:9b-q4_K_M` | `inference/models.rs:11`, `core/config.py`, `scripts/launch/inference.sh:4` |
| Embedding model | `qwen3-embedding:0.6b` | `inference/models.rs:13` |
| Vision model (only when the visual index is on; off by default) | `qwen2.5vl:7b` | `core/config.py:209` |

- `DOCKET_KERNEL_MODEL` overrides the planner only.
- One model is configured; there is no automatic routing.
- The native path refuses a `DOCKET_REWRITE_MODEL` that differs from the answer model.
- Every chat request sends `num_ctx`, `num_predict`, `temperature=0`, `seed=7`, `think` and `keep_alive` (`backend.rs:86-87`, `kernel/model.rs:250-280`). So the server's `OLLAMA_CONTEXT_LENGTH` and `OLLAMA_KEEP_ALIVE` do **not** control Docket's chat calls. Embedding calls send `keep_alive` but no context size, so the server default applies to the embedding model.
- Reasoning: the server's `/api/show` says whether a model reasons. `gpt-oss` takes `low|medium|high`; others are on or off. `auto` and `off` mean off for switch-type models. When reasoning is on, 1200 to 3600 tokens are added to both `num_predict` and `num_ctx`.
- A prompt that does not fit the window is refused, not truncated.

## 2. Configuration reference

### 2.1 Settings file

Path: `DOCKET_CONFIG_FILE`, else `$XDG_CONFIG_HOME/docket/provider.env`, else `~/.config/docket/provider.env`. With `DOCKET_ISOLATED=1` only an explicitly named file is read. `KEY=VALUE` lines, parsed and never executed; only allow-listed keys are taken. **A non-empty environment variable wins over the file.** **Verified** (`provider_env.rs`, `core/config.py:16-60`, `docket-env.sh:32-46`, `inference.sh:8-37`).

The four readers do not accept the same keys:

| Key | Service | Packaged launchers | Source launcher | Python |
|---|---|---|---|---|
| `OLLAMA_HOST`, `DOCKET_INFERENCE_HOST`, `DOCKET_INFERENCE_PROVIDER`, `DOCKET_INFERENCE_AUTH_ENV`, `DOCKET_INFERENCE_AUTH_FILE` | yes | yes | yes | yes |
| the three `DOCKET_ALLOW_*` opt-ins | yes | yes | yes (see 2.3) | yes |
| `DOCKET_GEN_MODEL`, `DOCKET_EMBED_MODEL`, `DOCKET_REASONING` | yes | yes | yes | yes |
| `DOCKET_QUERY_EXECUTION`, `DOCKET_WORKER_LIFECYCLE`, `DOCKET_KERNEL_MODEL`, `DOCKET_KERNEL_MODEL_ADDR`, `DOCKET_KERNEL_EMBED`, `DOCKET_KERNEL_PAGEREAD`, `DOCKET_PROFILE`, `DOCKET_ENCRYPT` | yes | yes | read by the service, but the launcher may set its own value first | no |
| `DOCKET_MODEL_KEEP_ALIVE` | yes | via the service | via the service | no |
| `SSL_CERT_FILE`, `DOCKET_NUM_CTX`, `DOCKET_NUM_PREDICT`, retries | **no** | **no** | **no** | **no** |

### 2.2 Variables

**Endpoint and security**

| Variable | Default | Effect | Where |
|---|---|---|---|
| `DOCKET_INFERENCE_HOST` | empty | model server URL; beats `OLLAMA_HOST` | `inference/mod.rs:247` |
| `OLLAMA_HOST` | `http://127.0.0.1:11434` | model server URL (also read by Ollama itself as its **bind** address) | `inference/mod.rs:248` |
| `DOCKET_QUERY_MODEL_ADDR` | unset | loopback override, native path only | `inference/mod.rs:231-242` |
| `DOCKET_INFERENCE_PROVIDER` | `ollama` | `ollama` or `openai_compatible` (Python only) | `inference/mod.rs:243-246`, `provider.py` |
| `DOCKET_ALLOW_REMOTE_INFERENCE` | false | allow a non-loopback host | `inference/mod.rs:65` |
| `DOCKET_ALLOW_INSECURE_REMOTE_INFERENCE` | false | allow remote plain http | `inference/mod.rs:66` |
| `DOCKET_ALLOW_REMOTE_PLANNER` | false | planner may use the remote server | `kernel/mod.rs:154-160` |
| `DOCKET_INFERENCE_AUTH_ENV` | unset | **name** of the variable holding a bearer token | `inference/mod.rs:253` |
| `DOCKET_INFERENCE_AUTH_FILE` | unset | path of a token file (not both); `~/` expands | `inference/mod.rs:254-280` |
| `SSL_CERT_FILE` | built-in roots | CA bundle that replaces the built-in roots | `inference/mod.rs:205-227` |

**Models and generation**

| Variable | Default | Effect | Where |
|---|---|---|---|
| `DOCKET_GEN_MODEL` | `qwen3.5:9b-q4_K_M` | answer model | `inference/models.rs:23` |
| `DOCKET_EMBED_MODEL` | `qwen3-embedding:0.6b` | search model; changing needs reindex | `inference/models.rs:27` |
| `DOCKET_KERNEL_MODEL` | answer model | planner model | `inference/models.rs` `planner_model` |
| `DOCKET_REASONING` | `auto` | `auto, off, low, medium, high` | `inference/models.rs:14` |
| `DOCKET_NUM_CTX` | 8192 (allowed 2048 to 1048576) | context window | `inference/mod.rs:39-52` |
| `DOCKET_NUM_PREDICT` | 1024 in the service; **4096** when a launcher applies `config/kernel-settings.json`; at most half the window; minimum 128 | longest answer | `inference/mod.rs:41-57` |
| `DOCKET_MODEL_KEEP_ALIVE` | 30m chat, 10m embedding | sent with each request | `kernel/model.rs:96-101`, `inference/mod.rs:31-36` |
| `DOCKET_INFERENCE_RETRIES` | 2 (service caps at 4) | repeats on dropped connection, 408, 429, 5xx | `query/model.rs:82-88` |
| `DOCKET_INFERENCE_RETRY_BACKOFF_SECONDS` | 0.5, doubling | pause between repeats | `query/model.rs:89-97` |
| `DOCKET_KERNEL_MODEL_RETRIES` | 2 (max 4) | planner repeats | `kernel/mod.rs` `from_env` |
| `DOCKET_KERNEL_MODEL_ADDR` | unset | planner loopback address | `kernel/mod.rs:147-153` |
| `DOCKET_KERNEL_EMBED` | unset (launchers set the embedding model) | turns on meaning-based memory | `kernel/mod.rs:225-238` |
| `DOCKET_KERNEL_EMBED_ADDR` | `127.0.0.1:11434` | memory embeddings; loopback only | `kernel/mod.rs:227-236` |
| `DOCKET_EMBED_QUERY_INSTRUCT` | false | instruction prefix on query embeddings | `query/model.rs` |
| `DOCKET_EMBED_BATCH_SIZE` | 32 | texts per embedding request (Python) | `core/config.py` |
| `DOCKET_EMBED_TOKENIZER` | `Qwen/Qwen3-Embedding-0.6B`, or `heuristic` | chunk token counter | `core/config.py`, `docket-env.sh`, `kernel.sh:215` |
| `DOCKET_QUERY_EXECUTION` | `rust` from the launchers | `python` sends document questions to the worker | `docket-env.sh:47`, `kernel.sh:234` |
| `ALPHA_GEN_LOG`, `ALPHA_GEN_CAP` | unset | development ledger and cap of model calls; leave the cap unset in production | `query/model.rs:74-80` |

Other Python-only knobs (`DOCKET_ANSWER_THINK`, `DOCKET_COMPUTE_MODEL`, `DOCKET_TABLE_QUERY_MODEL`, `DOCKET_VISION_MODEL`, `DOCKET_REWRITE_*`) are in `agent/python/src/docket/core/config.py`; `docket config --all` prints every setting with its source.

**Source-launcher variables** (`scripts/launch/`; packaged installs do not use them)

| Variable | Option | Effect |
|---|---|---|
| `KERNEL_INFERENCE_HOST` | `--ollama URL` | server, beats everything | 
| `KERNEL_GEN_MODEL` / `KERNEL_EMBED_MODEL` | `--model` / `--embed-model` | models |
| `KERNEL_ALLOW_REMOTE_INFERENCE` | `--allow-remote` | remote opt-in |
| `KERNEL_ALLOW_INSECURE_REMOTE_INFERENCE` | none | plain-http opt-in |
| `KERNEL_MODEL`, `KERNEL_MODEL_ADDR` | `--qwen4` sets them | planner model and loopback gate |
| `KERNEL_QUERY_EXECUTION` | `--rust-query` / `--python-query` | query path |
| `KERNEL_SEMANTIC` | none | `off` disables meaning-based memory |
| `KERNEL_WORKER_LIFECYCLE` | none | worker lifecycle |

**Ollama server variables** (set on the server, not on Docket). Source for all: https://docs.ollama.com/faq (**Verified**).

| Variable | Ollama default | Recommendation for Docket (Proposed) |
|---|---|---|
| `OLLAMA_HOST` | `127.0.0.1:11434` | keep loopback; publish through a reverse proxy |
| `OLLAMA_MODELS` | per OS, see 4.1 | dedicated large disk |
| `OLLAMA_NO_CLOUD` | off | **`1` always** |
| `OLLAMA_KEEP_ALIVE` | 5m | affects only callers that send none (Python worker); `30m` |
| `OLLAMA_NUM_PARALLEL` | 1 on most backends | size it, section 5 |
| `OLLAMA_MAX_LOADED_MODELS` | 3 x GPU count (3 on CPU) | at least 2 (answer and embedding) |
| `OLLAMA_MAX_QUEUE` | 512, then HTTP 503 | 64 to 256, so overload shows early |
| `OLLAMA_CONTEXT_LENGTH` | depends on VRAM: 4k under 24 GiB, 32k for 24-48, 256k at 48+ (https://docs.ollama.com/context-length) | `8192`, so the embedding model is not loaded with a huge window on big GPUs |
| `OLLAMA_FLASH_ATTENTION` | automatic | leave |
| `OLLAMA_KV_CACHE_TYPE` | `f16` | leave unless memory is short (`q8_0` about halves it) |
| `OLLAMA_ORIGINS` | local only | not needed by Docket |

The FAQ and the context-length page state the default window differently (4096 versus VRAM tiers). Set it explicitly.

### 2.3 Precedence and launcher differences - Verified

```mermaid
flowchart TD
  A["Command line option (source checkout)"]:::card --> B["Environment variable"]:::card
  B --> C["Settings file provider.env"]:::card
  C --> D["Built-in default"]:::card
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
```

Exceptions:

- **Source launcher** (`./docket start`): it removes **every** `DOCKET_*` variable from the environment (`kernel.sh:212`), re-applies `config/kernel-settings.json`, then exports what it decided. So shell values such as `DOCKET_NUM_CTX` or `DOCKET_MODEL_KEEP_ALIVE` are dropped. Put keep-alive in `provider.env`; change the window in `config/kernel-settings.json`. A token variable must not be named `DOCKET_*`.
- **Source launcher opt-ins**: a shell `DOCKET_ALLOW_REMOTE_INFERENCE=true` alone does nothing. Use the file, `--allow-remote`, or `KERNEL_ALLOW_REMOTE_INFERENCE` (`inference.sh:41-46`, `kernel.sh:165-169`). The planner opt-in may come from the shell.
- **Packaged launchers** (`docket`, `docket-daemon`, `docket-desktop`): pass the environment through; `kernel-settings.json` values apply only where unset.
- **Desktop settings screen** (`desktop/tauri/src/endpoint.rs`): saves `OLLAMA_HOST` and deletes `DOCKET_INFERENCE_HOST` and `DOCKET_KERNEL_MODEL_ADDR`. Accepts loopback `host:port`, or `https://host[:port]` only if remote was already allowed. It never writes an `ALLOW_` key. Applies at the next service start.
- **`docket-provider`** (`packaging/launcher/docket-provider`): `show`, `set-endpoint`, `set-provider`, `set-model`, `set-reasoning`, `allow-remote on|off`, `encrypt on`, `reset`. It has **no** command for the planner opt-in, the insecure opt-in or token settings (edit the file), and `set-endpoint` refuses a path prefix.

## 3. Topologies

```mermaid
flowchart TD
  subgraph A["A: one machine"]
    A1["Docket"]:::card --> A2["Ollama on loopback"]:::card
  end
  subgraph B["B: shared GPU server"]
    B1["Many Docket clients"]:::card -->|"TLS and token"| B2["Reverse proxy"]:::card
    B2 --> B3["Ollama on loopback of the server"]:::card
    B1 --> B4["Small local Ollama for memory"]:::card
  end
  subgraph C["C: air-gapped"]
    C1["Staging machine with internet"]:::card -->|"removable media"| C2["Offline server or workstation"]:::card
  end
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
```

## 4. Installing Ollama on each OS

### 4.1 Facts per OS

| | Linux | Windows | macOS |
|---|---|---|---|
| Requirement | NVIDIA driver 550+ (570+ for old cards) or AMD ROCm v7 | Windows 10 22H2+; NVIDIA 551.61+ | macOS 14+; Apple silicon uses GPU, Intel is CPU only |
| Models folder | `/usr/share/ollama/.ollama/models` (system service) | `C:\Users\<user>\.ollama\models` | `~/.ollama/models` |
| Logs | `journalctl -u ollama` | `%LOCALAPPDATA%\Ollama\server.log` | `~/.ollama/logs/server.log` |
| Updates | re-run installer | automatic (app); none for the zip | automatic (app) |

**Verified**: https://docs.ollama.com/linux, https://docs.ollama.com/windows, https://docs.ollama.com/macos, https://docs.ollama.com/gpu, https://docs.ollama.com/faq

Version: the development machine has Ollama **0.32.15** (Verified). The newest release seen on 2026-12-28 was **v0.40.26** (https://github.com/ollama/ollama/releases/latest). Pick one version, test Docket against it, and install that exact version everywhere. Which versions work with `qwen3.5` is **Unverified**.

### 4.2 Linux (service)

Install a pinned version (**Verified** method, https://docs.ollama.com/linux):

```bash
curl -fsSL https://ollama.com/install.sh | OLLAMA_VERSION=<pinned> sh
```

Configure with `sudo systemctl edit ollama` (**Proposed** values):

```ini
[Service]
Environment="OLLAMA_HOST=127.0.0.1:11434"
Environment="OLLAMA_NO_CLOUD=1"
Environment="OLLAMA_MODELS=/srv/ollama/models"
Environment="OLLAMA_CONTEXT_LENGTH=8192"
Environment="OLLAMA_KEEP_ALIVE=30m"
Environment="OLLAMA_NUM_PARALLEL=4"
Environment="OLLAMA_MAX_LOADED_MODELS=2"
Environment="OLLAMA_MAX_QUEUE=128"
```

```bash
sudo install -d -o ollama -g ollama /srv/ollama/models
sudo systemctl daemon-reload && sudo systemctl enable --now ollama && sudo systemctl restart ollama
ollama pull qwen3.5:9b-q4_K_M
ollama pull qwen3-embedding:0.6b
journalctl -u ollama | grep -i "cloud disabled"
```

On a single-user workstation use `OLLAMA_NUM_PARALLEL=1` or `2`.

### 4.3 Windows (model server)

Desktop app (**Verified** method): quit Ollama from the tray, add the variables in "Environment variables" for your account, start it again (https://docs.ollama.com/faq). It runs only while that user is logged in (**Unverified**).

Server without login (**Proposed**; the docs name the standalone zip and NSSM, https://docs.ollama.com/windows):

```powershell
Expand-Archive ollama-windows-amd64.zip C:\Ollama
nssm install Ollama C:\Ollama\ollama.exe serve
nssm set Ollama AppEnvironmentExtra OLLAMA_HOST=127.0.0.1:11434 OLLAMA_NO_CLOUD=1 OLLAMA_MODELS=D:\ollama\models OLLAMA_CONTEXT_LENGTH=8192 OLLAMA_KEEP_ALIVE=30m OLLAMA_NUM_PARALLEL=4
nssm set Ollama AppStdout D:\ollama\server.log
nssm set Ollama AppStderr D:\ollama\server.log
nssm start Ollama
$env:OLLAMA_HOST="127.0.0.1:11434"; C:\Ollama\ollama.exe pull qwen3.5:9b-q4_K_M
C:\Ollama\ollama.exe pull qwen3-embedding:0.6b
```

The zip does not auto-update, which makes it the better choice for pinning. NSSM is third-party software.

### 4.4 macOS (model server)

Install the dmg to Applications. Set variables with `launchctl setenv` and restart the app (**Verified**, https://docs.ollama.com/faq):

```bash
launchctl setenv OLLAMA_HOST 127.0.0.1:11434
launchctl setenv OLLAMA_NO_CLOUD 1
launchctl setenv OLLAMA_CONTEXT_LENGTH 8192
launchctl setenv OLLAMA_KEEP_ALIVE 30m
```

`launchctl setenv` probably does not survive a reboot (**Unverified**). For a permanent server use a LaunchDaemon running `ollama serve` with an `EnvironmentVariables` dictionary (**Proposed**; not in the Ollama docs), and do not also run the app.

### 4.5 Pinning model versions

- A tag such as `qwen3.5:9b-q4_K_M` can be republished. The documented pull request takes a model name; no digest option is listed (https://docs.ollama.com/api/pull, **Verified**).
- After pulling, record the full digest of each model: `curl -s http://127.0.0.1:11434/api/tags`. Keep it with the deployment notes.
- Do **not** pull again on production servers without a change ticket. Distribute one tested copy of the model store (4.6) instead of pulling on each machine (**Proposed**).
- Library page short IDs on 2026-12-28: answer model `56671c2ab938` (6.6 GB, https://ollama.com/library/qwen3.5/tags), embedding model `ac6da0dfba84` (639 MB, https://ollama.com/library/qwen3-embedding:0.6b). The repository records the full embedding digest `ac6da0dfba84a81fdbfbaf330198c33cd77c4cdfc53e8bc50eb581914a15621d`.
- A private alias for the **answer** model (`ollama cp qwen3.5:9b-q4_K_M docket-answer:2026-12`, then `DOCKET_GEN_MODEL=docket-answer:2026-12`) gives an explicit switch and rollback (**Proposed**, **Unverified**). Do not alias the embedding model after indexing: the index records its name.

### 4.6 Offline transfer

On a staging machine with internet, using the same Ollama version:

```bash
ollama pull qwen3.5:9b-q4_K_M && ollama pull qwen3-embedding:0.6b
sudo tar -C /usr/share/ollama/.ollama -cf models.tar models
sha256sum models.tar > models.tar.sha256
```

On the offline machine (Linux):

```bash
sha256sum -c models.tar.sha256
sudo systemctl stop ollama
sudo tar -C /usr/share/ollama/.ollama -xf models.tar
sudo chown -R ollama:ollama /usr/share/ollama/.ollama/models
sudo systemctl start ollama && ollama list
```

Copying the model directory is the method in `packaging/docs/MODELS.md`. Copying between operating systems (into `C:\Users\<user>\.ollama\models` or `~/.ollama/models`) is **Unverified**; check with `ollama list` and compare digests. If the staging store holds other models, use a clean store (`OLLAMA_MODELS`) so only the two are exported.

Alternative: import a GGUF with a Modelfile (`FROM /path/file.gguf`, then `ollama create name`; https://docs.ollama.com/import). The result may differ in chat template and reasoning support from the library model (**Unverified**), so it needs its own acceptance test.

Ollama itself: carry the Linux tarball, the Windows zip or the macOS dmg for the pinned version.

## 5. Sizing

**All numbers in this section are estimates unless labelled Verified. Measure on your hardware with `ollama ps` and `nvidia-smi`.**

Verified inputs: answer model download 6.6 GB; embedding model 0.64 GB; default window 8192; each Docket service works on **one document question at a time** (`api.rs:81`, one slot). The project's own recommendation, not a measured minimum, is 16 GB memory or more, a 12 GB graphics card and about 40 GB of disk (`README.md:169`). Ollama multiplies context memory by the number of parallel slots (https://docs.ollama.com/faq).

GPU memory estimate: `weights (about 6.6 GB) + about 1 GB overhead + slots x about 1 to 1.5 GB + embedding model about 1 to 1.5 GB`.

| Parallel slots | Estimated GPU memory | Suggested card | Rough users (occasional questions) |
|---|---|---|---|
| 1 | 9.5 to 10.5 GB | 12 GB | 1 |
| 2 | 10.5 to 12 GB | 16 GB | 2 to 8 |
| 4 | 12.5 to 15 GB | 16 to 24 GB | 8 to 25 |
| 8 | 16.5 to 21 GB | 24 GB | 25 to 50 |
| more | add a GPU or a second server | | |

- Reasoning on adds up to 3600 tokens of window per slot.
- Use the **same** `DOCKET_REASONING`, `DOCKET_NUM_CTX` and model on all clients. Different window sizes are likely to make Ollama reload the model (**Unverified**).
- Timeouts include queueing: 120 s planner, 240 s answer, 20 s for a query embedding on a warm model (120 s cold). If users see timeouts, add slots or servers. These limits are constants in the code.
- CPU only works but is slow (not measured here).
- Client machine in topology B: needs no GPU for chat, but imports still parse PDFs locally (up to 4 workers, about 4.5 GiB each in the worst case, `core/config.py` `PARSE_WORKER_BYTES`), so keep 16 GB of memory. A local Ollama with only the embedding model is needed for meaning-based memory.
- Disk on the server: about 8 GB per model set; keep two sets for rollback.

## 6. Topology A: everything on one machine

1. Install Ollama (4.2). Keep the default loopback bind. Set `OLLAMA_NO_CLOUD=1`.
2. Pull the two models.
3. Docket needs **no** model setting. For clarity, `~/.config/docket/provider.env` may hold:

```
DOCKET_GEN_MODEL=qwen3.5:9b-q4_K_M
DOCKET_EMBED_MODEL=qwen3-embedding:0.6b
```

4. Check: `docket doctor` (packaged) or `./docket diagnose` (source), then ask one question about a test document.

Do **not** set any `DOCKET_ALLOW_*` variable. No firewall change is needed; confirm with `ss -ltnp | grep 11434` that it listens on `127.0.0.1` only.

Windows or macOS "one machine": not possible natively today (fact 1). Running the Linux build in WSL2 or a Linux VM is **Proposed and untested**.

## 7. Topology B: shared on-prem GPU server

### 7.1 Server

1. Install and configure Ollama as in section 4, bound to `127.0.0.1`.
2. Pull the models.
3. Put a reverse proxy in front for TLS and authentication. The local Ollama API has **no authentication** (https://docs.ollama.com/api/authentication, **Verified**).
4. Open only 443.

nginx example (**Proposed**, not run). Docket uses only the six paths allowed below, so users cannot pull, delete or create models:

```nginx
# /etc/nginx/conf.d/docket-models.conf
# One line per user or team, so a token can be revoked alone. Keep this file mode 640.
map $http_authorization $docket_user {
    default                          "";
    "Bearer <random-token-for-team-a>"  "team-a";
    "Bearer <random-token-for-team-b>"  "team-b";
}
limit_conn_zone $docket_user zone=per_user:1m;
log_format docket '$remote_addr $docket_user $request_method $uri $status $request_time';

server {
    listen 443 ssl;
    server_name models.corp.internal;

    ssl_certificate     /etc/nginx/tls/models.fullchain.pem;
    ssl_certificate_key /etc/nginx/tls/models.key;
    ssl_protocols       TLSv1.2 TLSv1.3;

    access_log /var/log/nginx/docket-models.log docket;   # never log bodies: they hold document text
    client_max_body_size 32m;

    location ~ ^/api/(chat|generate|embed|show|tags|ps|version)$ {
        if ($docket_user = "") { return 401; }
        limit_conn per_user 4;

        proxy_pass http://127.0.0.1:11434;
        proxy_set_header Host localhost:11434;
        proxy_set_header Authorization "";
        proxy_http_version 1.1;
        proxy_buffering off;
        proxy_read_timeout 600s;
        proxy_send_timeout 600s;
    }
    location / { return 404; }
}
```

The `Host` header setting follows the proxy example in https://docs.ollama.com/faq. Generate tokens with `openssl rand -hex 32`. `proxy_read_timeout` matches the Python client's 600 s. A Python import makes several embedding calls, so raise `limit_conn` if imports are refused.

Certificate: use your internal CA. The certificate needs a subject alternative name matching the host clients type. If clients name the server by IP, the certificate needs an IP SAN (**Proposed**).

nginx also runs on Windows and macOS servers, or use the platform's proxy (IIS with ARR, Caddy). Those are **Unverified**.

### 7.2 Server firewall (Proposed)

```bash
# Linux
sudo ufw allow from 10.20.0.0/16 to any port 443 proto tcp
sudo ufw deny 11434/tcp
```

```powershell
# Windows
New-NetFirewallRule -DisplayName "Docket models TLS" -Direction Inbound -Protocol TCP -LocalPort 443 -RemoteAddress 10.20.0.0/16 -Action Allow
```

On macOS use the application firewall or a `pf` rule that passes only your client network to 443. On every OS the loopback bind is the main protection for 11434. Also block the server's outbound internet if policy requires it.

### 7.3 Each client

1. Token file (preferred over a variable):

```bash
install -m 700 -d ~/.config/docket
umask 077; printf '%s\n' '<this user token>' > ~/.config/docket/inference.token
```

2. `~/.config/docket/provider.env`:

```
DOCKET_INFERENCE_HOST=https://models.corp.internal
DOCKET_ALLOW_REMOTE_INFERENCE=true
DOCKET_ALLOW_REMOTE_PLANNER=true
DOCKET_INFERENCE_AUTH_FILE=~/.config/docket/inference.token
DOCKET_GEN_MODEL=qwen3.5:9b-q4_K_M
DOCKET_EMBED_MODEL=qwen3-embedding:0.6b
```

3. Private CA: set `SSL_CERT_FILE` in the environment of the user's session, so that the menu launcher sees it too (for example `~/.config/environment.d/docket.conf` on systemd desktops, **Proposed**):

```
SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt
```

First install the corporate CA into the system store (`update-ca-certificates`), then point the variable at the system bundle. That keeps public roots and adds yours. `SSL_CERT_FILE` affects other programs that honour it.

4. Local Ollama for memory (recommended): install Ollama on the client and pull **only** `qwen3-embedding:0.6b`. Without it, memory is matched by words only. This local server must be on loopback and has `OLLAMA_NO_CLOUD=1`. The planner does not need it when `DOCKET_ALLOW_REMOTE_PLANNER=true`.

5. Source checkout instead of a package: the same file works, or
   `./docket start --data <dir> --ollama https://models.corp.internal --allow-remote`.

6. Check: `docket doctor` must show the standing "Remote inference" warning, then a successful model listing. The service log shows `REMOTE INFERENCE ENABLED`.

What leaves the client: questions, retrieved passages, text being embedded, and with the planner opt-in, conversation, memory and mail text. Files, indexes and saved records stay on the client. Tell users this.

### 7.4 What does not work, or not fully, in topology B

- Memory embeddings cannot use the shared server (no TLS, token or remote support).
- `./docket diagnose` asks `/api/tags` **without the token**, so behind an authenticating proxy it reports the models as MISSING although they work (`docket.sh:88`). Use `docket doctor`.
- No client certificates (mutual TLS), no basic auth, no custom headers: bearer token only.
- No load balancing or failover in the client. One URL. Put balancing behind the proxy.
- No per-user quotas in Docket; do them at the proxy.
- Docket is still one service per user. There is no multi-user Docket server: this shares only the models.

A client-side TLS tunnel that listens on loopback would make every feature (including memory) work against the shared server, but Docket would then believe the text stays local and show no warning. Not recommended.

## 8. Topology C: air-gapped

1. On the staging machine collect, for pinned versions: Ollama installer or tarball; the exported model store (4.6); Docket's package or source with all build dependencies; document-analysis models (`docket models install --profile documents --from DIR`, see `packaging/docs/MODELS.md`); voice files if wanted; checksums for everything. Building Docket offline is outside this document.
2. Transfer, verify checksums, install.
3. Server and clients: `OLLAMA_NO_CLOUD=1`.
4. Do **not** use `docket models install --profile core` (fact 7).
5. Keep internet features off: web lookups (`DOCKET_LOOKUP`, the desktop setting), Gmail (only on with a client file), page reading (`DOCKET_KERNEL_PAGEREAD`). `DOCKET_PROFILE=core` disables voice, browser and computer control (`docket-env.sh`).
6. The launchers already set `HF_HUB_OFFLINE=1`. If the tokenizer asset is absent the packaged launcher uses `DOCKET_EMBED_TOKENIZER=heuristic`.
7. Disable automatic updates of the Windows and macOS Ollama apps by using the zip/`ollama serve` setups, and block outbound traffic at the firewall (**Proposed**).
8. Then follow topology A or B.

## 9. Health checks

| Check | Command | Meaning |
|---|---|---|
| Server up | `curl -s http://127.0.0.1:11434/api/version` | on the server |
| Models present | `curl -s http://127.0.0.1:11434/api/tags` | names and digests |
| Loaded and on GPU | `ollama ps` | want `100% GPU`; also shows the context size |
| Through the proxy | `curl -sS -H "Authorization: Bearer $(cat ~/.config/docket/inference.token)" https://models.corp.internal/api/tags` | TLS, token, routing. Add `--cacert` if needed. The header is visible in the local process list |
| Proxy rejects | same without the header | must be 401 |
| Docket client | `docket doctor`, `docket doctor --brief` | endpoint, models, index manifest |
| Running service | `docket config`, and the service API `GET /v1/status`, `/v1/models`, `/v1/config` over its Unix socket | effective settings and findings |
| Generation smoke | ask one question about a known test document | the only full proof; listing models does not load one |

Preload after a server restart (**Verified** method, https://docs.ollama.com/faq): `curl http://127.0.0.1:11434/api/generate -d '{"model":"qwen3.5:9b-q4_K_M","keep_alive":"30m"}'`. Note that a different context size on the first real request may reload it.

Monitoring (**Proposed**): alert on proxy 5xx and 503, request time over 60 s, GPU memory, disk, and a change in model digests.

## 10. Upgrade and rollback

```mermaid
flowchart TD
  A["Record current versions and digests"]:::card --> B["Stage the new version on a test server"]:::card
  B --> C["Run Docket acceptance questions"]:::card
  C --> D{"Good enough?"}:::card
  D -->|"yes"| E["Add to production, keep the old one"]:::card
  D -->|"no"| X["Stay on the old version"]:::card
  E --> F["Switch the client setting and restart"]:::card
  F --> G{"Problems?"}:::card
  G -->|"yes"| H["Restore the old setting"]:::card
  G -->|"no"| I["Remove the old model later"]:::card
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
```

**Ollama itself**: install the chosen version (Linux: `OLLAMA_VERSION=...`); roll back by installing the previous one. Back up the model store first. Whether an older version reads a store written by a newer one is **Unverified**.

**Answer model**: pull the new model under its own name, then `docket-provider set-model gen NAME` (or the desktop settings) and restart the service. Rollback is setting the old name. No reindex. Docket's prompts and checks were developed against specific models, so test with your own documents before switching. The project's default changed from `qwen3:14b` to `qwen3.5:9b` in December 2026.

**Fleet**: there is no central configuration. Distribute `provider.env` with your management tool.

## 11. Changing the embedding model, and reindex

Verified behaviour:

- The index keeps a manifest with the embedding model name, dimension and (from Python) digest (`knowledge/index/manifest.py`).
- Name or dimension mismatch: searching and writing are refused, by Python and by Rust (`intelligence/knowledge/src/library.rs:416-440`, `import/store.rs:352`).
- **Digest** mismatch (same name, new weights): only Python checks it. A library created by the Rust importer records `embed_digest: null` (`create.rs:202`), and the Rust query path does not check digests.
- `docket doctor` compares the configured name with the manifest, not live vectors.
- `docket reindex` re-embeds all stored chunks into scratch tables, swaps them in and writes the manifest last. The old index stays if it fails, and running it again continues. Originals are not re-parsed.

Procedure (**Proposed** order), **for every user's library**:

1. Back up: `docket backup <dest>`.
2. Close Docket (`docket-stop`, or `./docket stop`).
3. Make the new model available on the server, keeping the old one.
4. `docket-provider set-model embed NEW` (or edit `DOCKET_EMBED_MODEL`).
5. Run `docket reindex` with the same settings and library. From a source checkout:
   `DOCKET_DATA_DIR=<dir> PYTHONPATH=agent/python/src <venv>/bin/python -m docket reindex`
6. `docket doctor`, then restart and test.

Rollback: restore the old setting and reindex again, or restore the backup.

If an embedding tag was updated in place under the same name, reindex every library even though nothing complains. Also review `DOCKET_EMBED_TOKENIZER` and `chunk_max_tokens` for a model with a different tokenizer. Memory vectors are held only in process memory, so they need no reindex.

## 12. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| "The inference host X is not this machine ... No request was sent." | remote host without opt-in; or `OLLAMA_HOST=0.0.0.0` in the client environment | set the opt-in, or unset the variable |
| "... is remote and not https" | plain http | use TLS |
| "A token is never sent to a remote host over plain http" | token and http | use TLS |
| "the model server's certificate or TLS was not accepted" | private CA not given, wrong SAN, expired | `SSL_CERT_FILE` (7.3) |
| "SSL_CERT_FILE does not hold readable certificates" | wrong path or not PEM | fix the file |
| "the configured inference token could not be read" | missing or empty token file or variable; variable named `DOCKET_*` under the source launcher | fix the source |
| "the model server could not be reached" | down, firewall, proxy | curl checks in section 9 |
| HTTP 401/403 from the proxy | wrong token | the service does not retry; fix the token |
| HTTP 404 on import: model not installed | model name missing on the server | pull it, check spelling |
| HTTP 503 or long waits, then timeouts | queue full or too few slots | more slots or servers; check `ollama ps` |
| Documents answer but the chat window cannot plan | remote server without `DOCKET_ALLOW_REMOTE_PLANNER`, and no local Ollama | set the opt-in or run a local Ollama with the answer model |
| "native questions support only ollama" | `openai_compatible` with the Rust path | use Ollama, or `DOCKET_QUERY_EXECUTION=python` |
| "DOCKET_..._ADDR must be a loopback address" | remote value in a loopback-only setting | remove it; use `DOCKET_INFERENCE_HOST` |
| "the index was built with embedding model A but B is configured" | model changed | section 11 |
| Very slow, `ollama ps` shows CPU | GPU too small or driver | free memory, fewer slots, fix driver. Linux after suspend: reload `nvidia_uvm` (https://docs.ollama.com/gpu) |
| Python-path requests go to a corporate proxy | `HTTPS_PROXY` set | add the server to `NO_PROXY` |
| Settings changes have no effect | environment overrides file, or service not restarted, or source launcher dropped a `DOCKET_*` | `docket config` shows the source of each value |
| "DOCKET_REWRITE_MODEL: native questions use ..." | different rewrite model | unset it |

## 13. Alternative: llama.cpp and Qwen4 (experimental, briefly)

**Verified** from `agent/inference/`:

- `./docket start --qwen4` runs `llama-server` (model files in `~/docket-m7-models`, binary `~/docket-m7-llama/bin/llama-server`; override with `QWEN4_DIR`, `LLAMA_SERVER`) on `127.0.0.1:11601`, window 8192, one slot.
- `gate.py` listens on `127.0.0.1:11599`, accepts Ollama's `/api/chat`, translates to the OpenAI form, and forwards embeddings and other calls to Ollama on 11434. **Ollama is still required.**
- Docket's own window and reasoning settings are not what sizes llama.cpp; the server's flags do.
- `/api/tags` is answered by Ollama, so health checks are unlikely to list `qwen4` (**Unverified**).
- Source checkout only, Linux only, loopback only, not part of the package, weights not redistributed by the project. Do not use it for production.

**`openai_compatible`** (llama.cpp, vLLM, LM Studio): selected with `DOCKET_INFERENCE_PROVIDER=openai_compatible`. It works only in the Python worker (`/v1/chat/completions`, `/v1/embeddings`, `/v1/models`); `num_ctx` and `think` are dropped; the agent path, the chat planner, memory search and the Rust query path do not support it. It needs `DOCKET_QUERY_EXECUTION=python`, and the planner still needs a local Ollama. Real servers of this kind have only been exercised with mocks (`docs/development/CONFIGURATION.md`). `packaging/docs/INFERENCE-CONFIG.md` suggests it without stating these limits.

## 14. Gaps to close before production (Proposed)

1. One key list for all four `provider.env` readers, including `SSL_CERT_FILE`, `DOCKET_NUM_CTX`, `DOCKET_NUM_PREDICT`.
2. Use the OS trust store in the Rust client.
3. Let memory search use the configured endpoint under the same policy.
4. Say so (error or notice) when the planner falls back to the local server.
5. Check the embedding digest on the Rust import and query paths.
6. Refuse `:cloud` models when the policy says local.
7. Disable redirects and proxies in the Python `ollama` client.
8. Fix the model inventory (`qwen3:14b`) and send the token in `./docket diagnose`.
9. Run a real TLS and token deployment end to end. The code's remote paths have only mock-server evidence.
10. Windows and macOS client support.

## Sources

- https://docs.ollama.com/faq
- https://docs.ollama.com/linux
- https://docs.ollama.com/windows
- https://docs.ollama.com/macos
- https://docs.ollama.com/context-length
- https://docs.ollama.com/gpu
- https://docs.ollama.com/api/authentication
- https://docs.ollama.com/api/pull
- https://docs.ollama.com/import
- https://ollama.com/library/qwen3.5/tags
- https://ollama.com/library/qwen3-embedding:0.6b
- https://github.com/ollama/ollama/releases/latest
