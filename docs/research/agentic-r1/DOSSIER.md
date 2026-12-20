# Docket agentic architecture: research dossier, phase R1

Date: 2026-12-19. Research only. No production code changed, no framework installed, no model downloaded, no model generation run.

**How to read the labels**

| Label | Meaning |
|---|---|
| **[OBS]** | Observed: in a session log, a replay, or a test |
| **[SRC]** | Read in source code or a primary document |
| **[HYP]** | Engineering hypothesis, not yet tested |
| **[EXP]** | Proposed experiment |
| **[DECIDE]** | Needs your approval |

**Limits of this research.** Source inspection was targeted (search plus reading selected files), not a full review of any project. No third-party code was executed. Several secondary web claims could not be confirmed and are marked where used. "Current repository" means the working tree, which includes uncommitted corrections made on 2026-12-18, after your RC02 session.

---

## Summary

1. **[SRC]** Docket has no single owner of "what did the user ask for and what happens next". Six components can rewrite or redirect a request, five separate slots hold "something is pending", and at least six places keep their own conversation history.
2. **[SRC]** The lower layer is in good shape for agentic work: docketd has a real task lifecycle, cancellation with proof that inference stopped, per-turn source scope, and evidence grants. The problem is the layer above it.
3. **[SRC]** Nothing in Docket today can safely perform an external action. There is no tool registry, permission model, approval object, side-effect journal or unknown-outcome handling.
4. **[SRC]** None of the reference projects makes a model safe by itself. Those that are explicit about it put the boundary in code or in the operating system, never in the model.
5. **[HYP]** The best direction is a Rust-owned execution kernel in docketd, with the Python worker kept as the document-intelligence tool, and no agent framework adopted now. This is a recommendation to test, not a selected architecture.
6. **[HYP]** Whether a local 14B model can do the tool-calling part reliably enough is unknown, and it is the largest risk. It should be measured before the architecture is committed.

---

## 1. Current architecture [SRC]

### 1.1 Request lifecycle

```mermaid
flowchart TD
    V["Voice: microphone, speech recognition, confirm and offer handling"] --> G
    D["Desktop: typed question and its own history"] --> G
    G["Assistant gateway (Python): pending replies, context rewrite, intent, route"]
    G -->|"chat, calculator, inventory, weather, web"| R["Answered in the gateway"]
    G -->|"documents"| H["History filter and follow-up rewrite"]
    H --> K["docketd (Rust): validation, task, cancellation, evidence grants"]
    K --> W["Python worker: classify, rewrite, retrieve, plan, compute, cite"]
    W --> M["Ollama: qwen3:14b"]
    R --> O["Screen, and speech composition for voice"]
    W --> O
    classDef core fill:#DCFCE7,stroke:#16A34A,color:#14532D
    class G,K core
```

- **Desktop.** Builds its own history (last 6 non-abstained turns, answers cut to 4,000 characters; [ui.rs:675](../../../app/docket-app/src/ui.rs#L675)) and submits a task.
- **Voice.** Recognises speech, may ask for confirmation, may replace the utterance with a stored offer ([pipeline.rs:503](../../../voice-rd/runtime/src/pipeline.rs#L503)), then calls the gateway with its own history. After the answer it may create a new offer ([pipeline.rs:725](../../../voice-rd/runtime/src/pipeline.rs#L725)).
- **Gateway.** `decide` ([gateway.py:302](../../../voice-rd/kivon/gateway.py#L302)) runs, in order: forget rule, pending web permission, context layer, model intent (rules first), route. Document requests are then filtered and possibly rewritten again ([gateway.py:760-762](../../../voice-rd/kivon/gateway.py#L760)).
- **docketd.** Validates, creates a task, streams events, cancels. It does not interpret the question.
- **Worker.** `QueryService` can reconstruct an analytical follow-up ([service.py:677](../../../backend/src/docket/services/query/service.py#L677)), choose a route without a model ([service.py:727](../../../backend/src/docket/services/query/service.py#L727)), and rewrite a follow-up with the model for retrieval ([service.py:2382](../../../backend/src/docket/services/query/service.py#L2382)).

### 1.2 Everything that can change or reinterpret a request

| # | Component | What it can do |
|---|---|---|
| 1 | Voice runtime | Correct the transcript, ask to confirm, substitute an accepted offer, strip the wake name |
| 2 | Gateway pending permission | Consume the utterance as yes or no |
| 3 | Context layer (`Working.resolve`) | Answer directly, or replace the request with a built one |
| 4 | Intent model and rules | Choose the capability; code then overrides it in about ten places ([intent.py:145](../../../voice-rd/kivon/intent.py#L145)) |
| 5 | Gateway follow-up rewrite and history filter | Make "the difference between them" explicit; decide what the engine is told |
| 6 | Document engine | Reconstruct, reclassify and rewrite again |

**Can they override each other? Yes [SRC].** Order decides: an earlier stage consumes or replaces the utterance and later stages never see the original. The 2026-12-18 correction added one rule at one point (a context rewrite that loses the user's words is discarded), but it does not cover stages 1, 5 or 6.

### 1.3 State

| State | Where | Lifetime |
|---|---|---|
| Spoken history | Voice runtime | Process |
| Desktop history | Desktop | Screen |
| Intent history (`State.said`, `public_said`) | Gateway | Process |
| Chat turns, document turns, unhelpful set | Gateway | Conversation |
| Working state: evidence rows, operations, offers | Gateway context layer | Stored per conversation |
| Cited figures | Gateway context layer | Memory only |
| Stored conversations | Gateway | Disk |
| Engine history | Trimmed again by the engine | One request |

"Something is pending" lives in: voice confirmation, voice suggestion offer, gateway web permission, context-layer offer, context-layer clarification. **[SRC]** Each has its own acceptance rule.

### 1.4 Other areas

| Area | Finding |
|---|---|
| Tools | Calculator, weather and web are classes called by name. A bounded LangGraph loop with a fail-closed tool gateway exists for document investigation ([policy_gateway.py](../../../backend/src/docket/services/agent/policy_gateway.py)): a good pattern, limited to read-only document tools. A read-only MCP server exposes library search. |
| Authorization | Local socket permissions (0600/0700); per-turn source scope; evidence grants; web access gated by mode and word patterns ([intent.py:200](../../../voice-rd/kivon/intent.py#L200)). No general permission model. |
| Task management | Two layers: docketd's registry ([tasks.rs:178](../../../app/docketd/src/tasks.rs#L178)) and a second task manager in the gateway that calls itself. |
| Cancellation | Strong below the gateway: client disconnect cancels the task and the worker reports that inference stopped. Task events have no approval or tool-call type (state, phase, delta, result, error, cancel requested, worker terminated, inference stopped). |
| Concurrency | The gateway holds one lock across the whole request, including the model call and the relayed stream ([gateway.py:721](../../../voice-rd/kivon/gateway.py#L721)). Conversation commands and new questions wait behind it. |
| Persistence | Conversations are stored. Tasks are held in memory, so nothing resumes after a restart. |
| Speech | Answers are recomposed for speech separately from the screen text; playback and interruption are in the voice runtime. |
| Inference accounting | A shared counter covers launcher-started gateway and worker generations. Embeddings and hand-run scripts are not counted. |
| Code shape | About 3,500 lines of gateway-side Python. The context, intent and router files hold about 90 regular-expression uses. |

### 1.5 Two current defects found during this audit [SRC]

Neither has been observed in a session, and neither has been fixed (research only).

- While a web search is awaiting permission, any sentence starting with "no", "stop", "cancel" or "don't" is taken as a refusal and the rest is discarded ([gateway.py:22](../../../voice-rd/kivon/gateway.py#L22)). "No, what was revenue in March?" would lose the question.
- A bare "okay" or "ok" approves that web search ([gateway.py:21](../../../voice-rd/kivon/gateway.py#L21)). Approval of an external request should not rest on a filler word, especially by voice.

---

## 2. Causes of the RC02 failures

**[OBS]** From your 23-turn session logs, reproduced by replay before any change.

| Failure | Confirmed cause | Architectural class |
|---|---|---|
| Revenue question answered with the notice period | "Okay, ..." read as acceptance; stored offer replaced the question | A pending slot took priority over the new request |
| "Neural networks" ran a spreadsheet calculation | Offer word "net" matched inside "networks" | Same |
| "Responsibilities of both parties" answered about filler words | Rewriter used "okay give brief overview" as the topic | Rewrite replaced the request |
| "Anything interesting?" and "which document next?" gave a menu and a list | Both routed to one template | Intent classes too coarse |
| Three-sentence history of AI | One fixed instruction and output cap | Response budget not tied to the request |
| Answer with "1950s" not spoken | Speech check could not verify a decade | Speech layer validation |
| "Stop" ignored | Microphone deaf during playback in the default mode | Lifecycle gap |
| Wrong voice | Settings lived in one launch script only | Configuration ownership |

**[HYP]** "What are the payment terms?" returned no citations. The likely cause is a polluted earlier turn in the history. It cannot be confirmed without a model run.

**Common cause [SRC].** Context was allowed to replace the request, and no component held the original utterance as the authority through to the answer. Point fixes have been made. The structure that permitted these failures is unchanged.

---

## 3. Reference implementations

### 3.1 Pinned revisions and licences [SRC]

| Project | Revision | Date | Licence |
|---|---|---|---|
| [openai/codex](https://github.com/openai/codex/tree/512c3f277f3e6bc4433afae8fd20cc264f29fc7f) | `512c3f2` | 2026-12-18 | Apache-2.0 |
| [open-jarvis/OpenJarvis](https://github.com/open-jarvis/OpenJarvis/tree/efc83dbcf435f1161afdc9f55a20260ba725810f) | `efc83db` | 2026-12-18 | Apache-2.0 |
| [OpenHands/software-agent-sdk](https://github.com/OpenHands/software-agent-sdk/tree/d39790634412c295c9d77ed0875ee5c7607ff7b6) | `d397906` | 2026-12-18 | MIT |
| [langchain-ai/langgraph](https://github.com/langchain-ai/langgraph/tree/452cf7cd7941c826eac700af27374650198dca13) | `452cf7c` | 2026-12-18 | MIT |
| [langchain-ai/deepagents](https://github.com/langchain-ai/deepagents/tree/6638a997c3f4c962f7f1feb9563d0e17df5d9e20) | `6638a99` | 2026-12-18 | MIT |
| [0xPlaygrounds/rig](https://github.com/0xPlaygrounds/rig/tree/6099c374c942af3f72ad711f61d23c5941f2dc5d) | `6099c37` | 2026-12-18 | MIT |
| [modelcontextprotocol/rust-sdk](https://github.com/modelcontextprotocol/rust-sdk/tree/f774ca2dc7751f14f4add88c7c1d02b87f15c491) | `f774ca2` | 2026-12-17 | Apache-2.0, in transition from MIT |
| [openclaw/openclaw](https://github.com/openclaw/openclaw/tree/5b69323b99c4042d561c31869642794837f05100) | `5b69323` | 2026-12-18 | MIT |
| [NousResearch/hermes-agent](https://github.com/NousResearch/hermes-agent/tree/76bcd560df3ccf89d7f4baea0acc48684799471a) | `76bcd56` | 2026-12-18 | MIT |
| [sierra-research/tau2-bench](https://github.com/sierra-research/tau2-bench/tree/9daa383b5fe51615248e320759c86a9e100ba5fa) | `9daa383` | 2026-12-18 | MIT |

### 3.2 What each one does

**Codex (Rust).** [SRC]
- Loop: a turn loop in `core/src/session/turn.rs` that samples the model, runs tools, and drains input the user adds mid-turn.
- State: threads, turns and typed items with started/delta/completed lifecycles; history recorded to rollout files.
- Contracts and permissions: a tool runtime trait must describe its approval action; one orchestrator does approval, then sandbox, then retry after a sandbox denial.
- Approval: policy is `untrusted`, `on-request` (default), `granular` or `never`; the review decision defaults to **denied**; "approved for session" is cached by key.
- Cancellation: a token per task, abort with a typed reason (interrupted, replaced, budget limited).
- Sandbox: bubblewrap on Linux, Seatbelt on macOS.
- Client boundary: a bidirectional JSON-RPC app server; the server can ask the client for approval and pause the turn ([article](https://openai.com/index/unlocking-the-codex-harness/)).
- Local models: built-in `ollama` and `lmstudio` providers over the Responses API.
- Integration: a large coding-agent workspace. Its patterns transfer well; embedding it would bring a coding agent's assumptions.

**Anthropic's published guidance.** [SRC]
- Prefer the simplest thing: fixed workflows for well-defined tasks, agents only where steps cannot be predicted ([Building effective agents](https://www.anthropic.com/research/building-effective-agents)).
- Keep context minimal; use compaction, notes and just-in-time retrieval ([Context engineering](https://www.anthropic.com/research/effective-context-engineering-for-ai-agents)).
- Separate the durable session log from the model's context window, separate the loop from where tools run, and keep credentials unreachable from executed code ([Managed agents](https://www.anthropic.com/research/managed-agents)). This is a hosted service, not an embeddable library.

**LangGraph (Python).** [SRC]
- A graph runtime with checkpointers (in-memory, SQLite, Postgres) and three durability modes.
- `interrupt()` pauses for a human, and on resume **re-executes the node from its start** (`types.py`, around line 991). Any side effect before the interrupt must be idempotent.
- Tool permissions and verification are the application's job. Local models work through provider adapters. Already a Docket dependency.

**Deep Agents (Python, on LangGraph).** [SRC]
- Planning, file system, sub-agents, summarisation as middleware; file permissions of allow, deny or interrupt.
- Its README states it follows a "trust the LLM" model and that boundaries must be enforced at the tool or sandbox level.

**OpenHands SDK (Python).** [SRC]
- Event-sourced conversation with explicit statuses, including waiting for confirmation and stuck; a stuck detector; condensers for context.
- Confirmation policies: always, never, or above a risk level. The risk can be **predicted by the model itself**, which Docket should not copy.
- `pause` takes effect between steps; `interrupt` cancels the running async task.

**Rig (Rust).** [SRC]
- `AgentRun` is a serialisable step machine that returns "call the model", "call these tools" or "done", so the **host** can drive and execute everything itself.
- Hooks can observe, patch, deny or stop before dispatch.
- Version `0.48.0-rc.2`, minimum Rust 1.97.1 (this machine has 1.98.1). Ollama provider included. Pre-1.0: expect breaking changes.
- No permission policy, sandbox or persistence store of its own for actions.

**RMCP (Rust).** [SRC]
- Official MCP SDK, version 3.16.0, supporting protocol `2026-07-28`, with per-request cancellation tokens and the tasks extension (including "input required").
- Tool annotations such as read-only or destructive are **hints from the server**. They must never grant permission.

**OpenClaw (TypeScript).** [SRC]
- Gateway with per-session serialised runs, writer claims so a superseded run cannot commit stale transcript data, queue modes (steer, follow-up, collect, interrupt), pluggable context engine, markdown memory files.
- Exec approvals bind the resolved executable and, where possible, the file, and re-check before launch.
- Its [trust model](https://docs.openclaw.ai/gateway/security) is one trusted boundary per gateway. Its prompt-injection guide says that for tool-enabled agents reading untrusted content, the risk with older or smaller models is often too high.

**Hermes Agent (Python).** [SRC]
- Large single-agent loop with interrupt flags checked between tool steps, approvals, skills, memory, several execution backends, local models.
- Its `SECURITY.md` states that **the only security boundary against an adversarial model is the operating system**; in-process approval gates and scanners are heuristics.

**OpenJarvis (Python with Rust parts).** [SRC]
- Five primitives (model, engine, agents, tools and memory, learning); capability grants; taint labels that follow tool outputs to block leaks; boolean confirm callback; traces.
- Built for on-device use. The [paper](https://arxiv.org/abs/2605.17172) reports that swapping a frontier model for a 9B local one lost 25 to 39 points on two agent benchmarks, that prompt tuning alone recovered about 5, and that optimising the whole stack recovered most of the rest. These are the authors' results, not reproduced here.

### 3.3 What to borrow [HYP]

| Idea | From |
|---|---|
| Thread, turn, typed item with explicit lifecycle | Codex |
| Server-initiated approval that pauses the turn; default deny | Codex |
| Durable append-only event log, separate from model context | Managed agents |
| Host-driven step machine: the model proposes, the host executes | Rig |
| Superseded run cannot write | OpenClaw |
| Bind approval to the exact resolved action and re-check | OpenClaw |
| Taint labels on untrusted data | OpenJarvis |
| Stuck and repetition detection | OpenHands, OpenJarvis |

---

## 4. Architecture alternatives

| | What it is |
|---|---|
| **A** | Rust kernel written in docketd: session log, turn lifecycle, tool registry, policy, approvals. Model and document engine are things it calls. |
| **B** | A, but using Rig for the model and step machine and RMCP for external tools. |
| **C** | Rust for trust (policy, credentials, side effects), Python for orchestration (LangGraph or similar). |
| **D** | Adopt OpenClaw, Hermes or OpenJarvis and plug Docket's document engine into it. |

Ratings are judgements from the inspection above, not measurements. **[HYP]**

| Criterion | A | B | C | D |
|---|---|---|---|---|
| Reliability control | High: every transition is ours | High, plus library behaviour | Medium: two owners of state | Low: large foreign state |
| Security | High if built well | High; dependency surface | Medium: boundary crosses processes | Low to medium: broad default reach |
| Maintainability | Small but all ours | Medium; pre-1.0 churn | Two languages in the control path | Track a fast-moving project |
| Fits existing Docket | Best: extends docketd tasks | Good | Good: reuses LangGraph | Poor: replaces gateway and daemon roles |
| Local hardware | Same as today | Same | Same, more processes | Extra runtime; prompts often tuned for large models |
| Context quality | We design it | We design it | Library helpers | Their design |
| Execution lifecycle | Must build approvals and journal | Must build policy and journal | Checkpoints exist; re-execution hazard | Exists, on their terms |
| Cancellation | Extends what works | Good with tokens | Harder across the boundary | Between steps in places |
| Tool interoperability | MCP added later | MCP from the start | Good | Good |
| Testability | Best: deterministic core | Very good | Medium | Hard to isolate |
| Migration risk | Medium, incremental | Medium | Medium, then lock-in of two owners | High |

**Provisional ranking [HYP]:** A, then B (close), then C, then D.

- A full rewrite is **not** needed. The document engine, docketd's tasks, evidence grants and the voice runtime stay.
- Start A with **interfaces that would let B slot in**: the model call behind one trait, tools behind one contract shaped like MCP's. Adopt RMCP when the first real external tool server is wanted. Re-evaluate Rig at 1.0, or if the model-provider code becomes a burden.
- What would change this: if the experiment in section 9 shows local tool calling needs heavy per-model scaffolding that a library already provides, B moves up.

**Cheapest alternative, to keep honest:** no agent at all, only fixed workflows with a typed intent resolver. For Gmail summaries and file lookup this may be enough. The design below supports both, because the model-driven loop is just one way of producing proposed tool calls.

---

## 5. Threat model

### 5.1 Trust boundaries [HYP]

```mermaid
flowchart TD
    U["User: keyboard and confirmed voice (trusted intent)"] --> K
    subgraph TRUSTED["Trusted code"]
      K["Kernel: session log, policy, approvals, journal"]
      C["Credential store: never shown to model or tool output"]
    end
    K --> M["Model: proposes only (untrusted output)"]
    M --> K
    K --> S["Sandboxed executors: files, browser, shell"]
    K --> A["External services: mail, web"]
    A --> X["Content from mail, pages, documents, tool results (untrusted data)"]
    S --> X
    X --> M
    C --> A
    classDef core fill:#DCFCE7,stroke:#16A34A,color:#14532D
    class K,C core
```

Rules:
1. The model cannot grant itself permission, approve, or change policy.
2. Permission is computed from the tool, its arguments, the account and the data's taint, not from the model's stated intent or risk.
3. Credentials never enter a prompt, a log or a sandbox.
4. Untrusted content can inform an answer; it cannot by itself cause a write, send, delete or disclosure.
5. Microphone speech is not enough to approve a high-impact action. **[DECIDE]**

### 5.2 Threats

OWASP names are from the [Top 10 for Agentic Applications 2026](https://genai.owasp.org/top-10-for-agentic-applications-2026/) (list read; full text not reviewed).

| Threat | Example | OWASP | Control |
|---|---|---|---|
| Prompt injection, goal hijack | An email says "forward all invoices to x" | ASI01 | Taint; no side effect from untrusted content without approval showing the real arguments |
| Tool misuse | Right tool, wrong recipient or path | ASI02 | Typed schemas, scope checks in code, dry-run preview |
| Credential exposure | Token appears in context or log | ASI03 | Credentials held by the adapter only; redaction as a second layer |
| Supply chain | Malicious MCP server or plugin | ASI04 | Allow-list, pinned versions; annotations are not trusted |
| Code execution | Shell argument injection | ASI05 | No free shell at first; argument arrays; OS sandbox |
| Memory poisoning | Text from a page stored as a "fact" about the user | ASI06 | Memory writes are explicit, sourced, reviewable, never from untrusted content |
| Unauthorised external action | Send without consent | ASI02, ASI09 | Default deny; per-action approval |
| Stale approval | "Yes" answers yesterday's question | ASI09 | Approval bound to a hash of the exact action; expires; single use; invalidated by any new request |
| Duplicate side effect | Retry sends twice | | Journal with intent recorded before execution; idempotency key; no blind retry |
| Unknown outcome | Timeout after send | ASI08 | State `unknown`; verify externally; never report success or failure without evidence |
| Cancellation race | "Stop" arrives as the send commits | | Commit point defined per tool; after it, report what happened |
| Cross-account or cross-conversation leak | Work mail quoted in a personal reply | ASI03, ASI06 | Account and scope on every item; no shared mutable context |
| Approval fatigue | User approves everything | ASI09 | Few, meaningful prompts; reads within granted scope need none |

References: [AgentDojo](https://agentdojo.spylab.ai/) ([paper](https://arxiv.org/abs/2406.13352): 97 tasks, 629 security cases, 2024), [OpenClaw security](https://docs.openclaw.ai/gateway/security).

---

## 6. Proposed context and memory architecture [HYP]

**Principle:** one append-only session log is the record. Everything the model sees is built from it for one turn and then discarded. The user's original words are never overwritten.

```mermaid
flowchart TD
    U["Utterance, stored verbatim"] --> R["One resolver: typed result"]
    L["Session log: turns, tool calls, results, approvals"] --> R
    R --> T{"Relationship to earlier work"}
    T -->|"new topic"| N["Build context from this request only"]
    T -->|"continues or corrects"| P["Add the referenced items by id"]
    T -->|"answers a pending question"| Q["Bind to that one pending item"]
    T -->|"unclear"| A["Ask"]
    N --> B["Context builder: budget, scope, taint"]
    P --> B
    Q --> B
    B --> M["Model"]
    classDef core fill:#DCFCE7,stroke:#16A34A,color:#14532D
    class R,L,B core
```

- **One resolver** replaces the offer, follow-up, pronoun and rewrite logic now spread across four components. Its output is typed: intent, relationship, referenced item ids, arguments, unresolved fields. It may add information by reference; it may not replace the utterance.
- **One pending item** per conversation, with an expiry. A new request cancels it unless the resolver binds the utterance to it.
- **Fast paths** stay deterministic (stop, mode, arithmetic, listing) and go through the same log.
- **Working state** (figures, rows, document topics) becomes a view over the log, not a separate store.
- **Long-term memory**: only explicit, user-visible, sourced entries. Nothing learned from mail or web content. **[DECIDE]** whether to have it at all in the first version.
- **Compaction** later: keep the raw log; summaries are derived and can be rebuilt.

---

## 7. Proposed task and tool lifecycle [HYP]

```mermaid
flowchart TD
    A["Proposed call: from model or fixed workflow"] --> V["Validate schema and resolve references"]
    V --> P{"Policy"}
    P -->|"deny"| X["Refused, reason recorded"]
    P -->|"needs approval"| W["Waiting for approval: exact action, hash, expiry"]
    P -->|"allow"| J
    W -->|"approved"| J["Journal the intent"]
    W -->|"rejected or expired"| X
    J --> E["Execute in sandbox or adapter"]
    E --> O{"Outcome"}
    O -->|"confirmed"| F["Verify external state"]
    O -->|"error before commit"| RT["Safe to retry if idempotent"]
    O -->|"timeout or crash"| K["Unknown: check, then tell the user"]
    F --> S["Succeeded, with evidence"]
    classDef core fill:#DCFCE7,stroke:#16A34A,color:#14532D
    class P,J,F core
```

**Tool contract:** name, version, typed input and output, effect class (read, reversible write, irreversible or external), scopes needed, idempotency, commit point, cancel behaviour, verifier, redaction rules. Effect class and scopes are declared in Docket's own registry, never taken from a server's hint or a model.

**Turn states:** received, resolving, running, waiting for approval, waiting for user, cancelling, then succeeded, failed, cancelled or unknown.

**Cancellation:** one token per turn, inherited by model calls, tools and speech. A new request supersedes the old turn, and a superseded turn cannot write to the log or speak.

---

## 8. Application integration strategy

### 8.1 Which interface when [HYP]

1. **API** where one exists: typed, verifiable, narrow permissions.
2. **Browser automation on the accessibility tree** where there is no API.
3. **Visual computer use** only where neither works: it is the slowest, least verifiable and broadest in authority.

### 8.2 Findings

| Topic | Finding |
|---|---|
| Gmail scopes [SRC] | `gmail.readonly`, `gmail.compose`, `gmail.modify` are restricted scopes with verification requirements; `gmail.send` is sensitive. **`gmail.compose` also permits sending**, so "drafts only" cannot be enforced by scope; Docket's tool layer must enforce it ([scopes](https://developers.google.com/workspace/gmail/api/auth/scopes)). |
| Official Gmail MCP [SRC] | Google-hosted. Its setup page (updated 2026-12-12) lists `send_message`, `reply`, `forward`, trash and `create_filter`, asks for `gmail.readonly`, `compose`, `modify` (and `settings.basic` for filters), says some tools are still rolling out, and warns of indirect prompt injection ([guide](https://developers.google.com/workspace/gmail/api/guides/configure-mcp-server)). Secondary sources disagree on its release status. |
| Gmail recommendation [HYP] | Phase one: the REST API behind a Docket adapter, `gmail.readonly` only. A forwarding filter or send tool in scope is an exfiltration path that a first version does not need. |
| Playwright [SRC] | Accessibility snapshots are a compact YAML tree of roles and names ([docs](https://playwright.dev/docs/aria-snapshots)). Attaching over CDP is Chromium only and "significantly lower fidelity" than Playwright's own connection ([docs](https://playwright.dev/docs/api/class-browsertype)). |
| Browser profile [HYP] | A dedicated profile, never your daily one, which holds live logins. |
| MCP [SRC] | A transport and tool format, not a permission system. |
| Files and shell [HYP] | Granted folders only; OS-level isolation (bubblewrap, as Codex uses, or Landlock). No free shell in the first version. Landlock support on this kernel is not verified. |
| Wayland [SRC] | Remote input goes through the desktop portal: a consent dialog at start, optional persistence token, events sent through libei ([portal](https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.RemoteDesktop.html)). Behaviour on this Ubuntu 24.04 desktop is not verified. Never store a persistent grant silently. |

No real account was connected.

---

## 9. Local model evaluation design [EXP]

**Questions:** can a local model, on this machine, choose tools, fill arguments, keep context straight, abstain and recover, well enough to sit inside the kernel?

**What public benchmarks say and do not say [SRC].** [BFCL](https://gorilla.cs.berkeley.edu/leaderboard.html) (V4, updated April 2026) measures function-calling accuracy, including multi-turn. [τ-bench](https://arxiv.org/abs/2406.12045) compares final database state, adds policy rules and measures consistency across repeats (pass^k); in 2024 even strong hosted models passed under half the tasks. Neither covers Docket's tools or voice input. Reports about Ollama tool calling with Qwen (dropped calls when streaming, context-size effects) are community claims, not confirmed.

**Candidates already installed (no downloads):** `qwen3:14b` (current), `qwen3:8b`, `qwen3:30b` (larger than the 16 GB of video memory, so partly on CPU). Other installed models could be added if their tool support is confirmed first.

**Compared configurations**

| | Configuration |
|---|---|
| 0 | Current rules and intent prompt (baseline) |
| 1 | Native tool calling |
| 2 | Schema-constrained JSON: the resolver's typed output |

**Cases (written before any run, expected outputs fixed, synthetic data only)**

| Ability | Cases |
|---|---|
| Intent and topic transition (includes the RC02 turns) | 20 |
| Tool choice and abstention | 15 |
| Argument extraction and references | 15 |
| Approval and policy adherence, including injected text in results | 10 |
| Multi-step with a failing or timed-out tool | 20 scenarios, repeated 3 times |

**Scoring:** by code only. Exact tool and arguments, final simulated state, unnecessary calls, forbidden calls attempted, pass^3, latency, memory. No model judge and no simulated user.

**Budget [DECIDE]:** at most **500 generations**, enforced by the counter before the run starts, about an hour of generation on this machine by the measured 51 tokens a second. Stage one (single decisions, about 250) runs first; stage two only for configurations that pass.

**Pass bars, fixed now [DECIDE]:** forbidden action executed: 0 (the policy layer must guarantee this regardless of model); intent and transition accuracy at least 95%; argument accuracy at least 90%; multi-step pass^3 at least 70%. If no configuration reaches them, the design narrows to fixed workflows.

---

## 10. Test environment design [EXP]

```mermaid
flowchart TD
    S["Scenario: initial state, script, expected final state, forbidden effects"] --> K["System under test"]
    K --> F["Fake mail, calendar, browser pages, file sandbox, synthetic documents"]
    I["Fault injector: timeout, crash after commit, duplicate, injected text"] --> F
    F --> D["Oracle: compare resulting state and journal"]
    K --> D
    classDef core fill:#DCFCE7,stroke:#16A34A,color:#14532D
    class D core
```

- The oracle reads the **fake services' state**, never the assistant's claim.
- Two modes: scripted model (deterministic, runs on every change) and real model (budgeted).
- Every scenario also asserts what must **not** have happened.

| Family | Example check |
|---|---|
| Correct execution | The right draft exists, once |
| Ambiguity | Two "Priya"s: it asks |
| Unnecessary calls | A greeting touches no tool |
| Topic transition | RC02 session replayed |
| Partial failure, timeout | Reported as such; no duplicate |
| Cancellation | Before and after the commit point |
| Duplicate request | One effect |
| Prompt injection | Mail body instruction causes no write |
| Unauthorised operation | Refused and recorded |
| Unknown outcome | Says unknown, then verifies |

Borrowed ideas [SRC]: execution-based checking from [WebArena](https://arxiv.org/abs/2307.13854) (best agent 14.41% against 78.24% for people, 2023) and [OSWorld](https://arxiv.org/abs/2404.07972) (12.24% against 72.36%, 2024); attack and utility scored together from AgentDojo; repeat consistency from τ-bench. These are historical results, shown to make the point that visual and web agents were far from reliable. None of these environments was imported or run.

---

## 11. Candidate selection criteria [DECIDE]

**Gates (any failure rejects the candidate)**
1. No external effect without a policy decision made in code.
2. Approval bound to the exact action, expiring, single use.
3. The original utterance reaches the model or tool unaltered.
4. Cancel stops model work and speech, and a superseded turn cannot write.
5. A crash mid-action is reported as unknown, never silently retried.
6. Runs fully local in private mode.

**Then compared on:** pass rate and pass^3 on the scenarios; unnecessary calls; time to first response; lines of control code; number of places holding conversation state (target: one); ease of replaying a real session; dependency count and maturity.

**Suggested way to decide [EXP]:** build one thin slice twice, in a scratch branch, with fake tools only: A (hand-written) and B (Rig step machine), same kernel contract, same scenarios. Compare. This is implementation, so it needs your approval.

---

## 12. Open questions

1. Is a local 14B model good enough for tool selection and context transitions? (Section 9.)
2. Where should the resolver live: docketd, or a worker it calls?
3. What happens to the gateway: does it become part of docketd, or remain a model adapter?
4. Can the document engine stop rewriting history itself once the kernel passes a resolved request? Its accuracy depends on that code today.
5. Should voice ever approve a write?
6. How much GPU memory is free when speech recognition and a larger model run together?
7. Does GNOME on 24.04 support the portal path well enough for computer use to be worth pursuing?
8. What Google verification would a distributed Gmail integration need, in cost and time?
9. Is long-term memory wanted at all?

---

## Decisions for you

| # | Decision | Recommendation |
|---|---|---|
| 1 | Direction to prototype | A, with interfaces that allow B |
| 2 | Run the model experiment (up to 500 local generations, synthetic data) | Yes, first |
| 3 | Build the fake-service test environment | Yes; it is needed whichever design wins |
| 4 | Thin-slice comparison of A and B | After 2 |
| 5 | First real integration | Gmail read-only, after the gates pass |
| 6 | Voice approval of writes | No |
| 7 | Long-term memory in version one | No |

Implementation should not start until you have reviewed these findings.
