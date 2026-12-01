# Future Directions: Research and Decisions

Status: **Research and proposed decisions, not implementation.** Researched 2026-10-11 for one Ubuntu PC with an AMD RX 9070 XT (16 GB VRAM), 30 GB RAM, local Ollama inference, immutable originals and answers citing stored evidence. Updated with read-only machine inspection on 2026-10-11. No Docket runs, generation requests, model loads, benchmarks, installations or live-library access were performed.

[18-current-architecture.md](18-current-architecture.md) is the implementation authority. [19-advanced-alternatives-research.md](19-advanced-alternatives-research.md) owns search, reranking, answer-model selection, whole-folder reading, spreadsheet computation, sentence verification, prompt optimisation and document-parser comparisons; those decisions are not reopened here. [17-library-and-ingestion-experience.md](17-library-and-ingestion-experience.md) supplies library intent, but its historical implementation audit predates part 18. Likewise, the later measured results in [08-evaluation-and-benchmarks.md](08-evaluation-and-benchmarks.md) take precedence over that document's older status text.

## Evidence and decision rules

- **Measured:** existing Docket results reported in parts 18 and 08, offline percentile summaries of those saved runs, and the explicitly dated, read-only machine snapshots below. Inventory observations are not performance benchmarks. Repository behavior is identified separately as **Current**, with a local reference; it is not a benchmark.
- **Primary:** directly checked maintainer documentation, official model cards, specifications or research by the authors. Published benchmark results are author results, not results on Docket.
- **Secondary:** a claim not confirmed against a primary source, including predictions of Docket-specific performance. Such claims never justify a default by themselves.
- **Adopt:** recommended next implementation, subject to normal validation. **Trial:** an isolated experiment must decide. **Watch:** defer until a named prerequisite changes. **Skip:** poor fit for the current constraints. These are proposed verdicts, not previously user-approved product decisions.

Sources are current documentation checked on 2026-10-11 and dated 2025–2026 releases/specifications where available. Mature standards and tools also have older origins; a current documentation page does not make an old technique a 2026 invention. Moving `latest`/`master` pages describe the fetched upstream snapshot, not the installed versions. Pin release/build, driver, model digest, quantisation, context and prompt recipe in any later experiment.

**Measured constraints:** search misses account for about 70% of failures; the agent path scored 47.3% against 81.8% for the fixed pipeline, as recorded in part 08. **Project owner’s observation:** answers take approximately 5–70 seconds; this range is not a measured percentile. Exact per-run p50/p90 summaries, recomputed from saved synthetic evaluation records, are distinguished from that observation in §1. More orchestration calls are therefore a cost to prove worthwhile, not an assumed improvement.

**Common experimental gate.** All experiments below are future proposals. Use synthetic/public fixtures and a fresh temporary `DOCKET_DATA_DIR`; never use the live directory or home backups. Establish baseline noise, use paired questions and report p50/p90 plus accuracy, retrieval, wrongful abstention and failure categories. Any change to ingestion, prompts, routing, models or inference behavior must pass part 08: original recall 33/33 and zero wrongful abstentions, extended-set regression review, and three repeats before changing a default. Freeze held-out inputs before choosing a candidate. Small trial thresholds below are screening rules, not substitutes for that gate. Real-document experiments require the separately consented, private copied slice in §4.

## 1. Speed and responsiveness

```mermaid
%%{init: {'theme':'base','flowchart':{'curve':'basis','nodeSpacing':40,'rankSpacing':46},'themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
flowchart TB
    A("Question admitted and progress shown") --> B("Wait for the local model")
    B -.->|cold| C("Load weights if not resident")
    B -->|resident| D("Rewrite and retrieve evidence")
    C --> D
    D --> E("Prefill the evidence prompt")
    E --> F("Decode a provisional answer")
    F --> G("Check citations and current access")
    G --> H("Accept, repair once or abstain")
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    classDef off fill:#F3F4F6,stroke:#E5E7EB,stroke-dasharray:4 3,color:#111827;
    class A,B,D,G,H card;
    class E,F key;
    class C off;
```

Proposed timing boundaries: measure waiting, loading, prefill and decoding separately; provisional tokens are not an accepted answer.

**Today — Current:** generation returns a completed string; the gateway has no streaming contract. Follow-up rewriting and optional compute planning share `qwen3:14b`; the gateway already accepts a per-call model override. Answers use 8,192 context tokens, a 1,024-token answer reserve, thinking on and temperature 0.6. The embedder is `qwen3-embedding:0.6b`. Indexing pauses between files while a question runs, and an in-flight model call is not interruptible. These facts come from part 18 §§7–10,16 and the inference gateway. There is no documented measurement of cold loading, prefix-cache hits or residency on this PC.

> **Measured on this PC — 2026-10-11, read-only snapshot**
>
> Ollama client/server: **0.32.15**. `ollama ps` returned no loaded models; no generation request was sent.
>
> GPU 0: **AMD Radeon RX 9070 XT**, `gfx1201`; VRAM **17,095,983,104 bytes total**, **1,481,891,840 bytes used** (about 15.92 / 1.38 GiB). GPU 1: **AMD Radeon Graphics**, `gfx1036`, 536,870,912 bytes total / 26,173,440 used.
>
> `nproc`: **32 available logical processors**. `free -g`: **30 GiB RAM total**, 9 used, 4 free, 20 available; swap 1 GiB total, 0 used. Values are rounded snapshots, not peak usage or memory headroom during inference.
>
> Sources: `ollama --version`, `ollama ps`, `rocm-smi --showmeminfo vram`, `rocm-smi --showproductname`, `nproc`, `free -g`. Package versions and OS/kernel are in §5. An idle inventory does not establish GPU acceleration or backend performance.

**Measured installed models:** `ollama list`, same inspection. Sizes below are Ollama's displayed storage sizes, not measured inference VRAM. IDs are displayed short IDs, not full digests; quantisations were not inspected.

| Installed model | Displayed ID | Displayed size |
| --- | --- | --- |
| qwen3:30b | ad815644918f | 18 GB |
| qwen3-embedding:0.6b | ac6da0dfba84 | 639 MB |
| llama3.2-vision:11b | 6f2f9757ae97 | 7.8 GB |
| minicpm-v:8b | c92bfad01205 | 5.5 GB |
| qwen2.5vl:7b | 5ced39dfa4ba | 6.0 GB |
| devstral:24b | 9bd74193e939 | 14 GB |
| codestral:22b | 0898a8b286d5 | 12 GB |
| qwen3:14b | bdbd181c33f2 | 9.3 GB |
| gemma3:12b | f4031aab637d | 8.1 GB |
| deepseek-r1:14b | c333b7232bdb | 9.0 GB |
| qwen2.5-coder:14b | 9ec8897f747e | 9.0 GB |
| phi4:14b | ac896e5b8b34 | 9.1 GB |
| deepseek-r1:8b | 6995872bfe4c | 5.2 GB |
| qwen3:8b | 500a1f067a9f | 5.2 GB |
| qwen2.5-coder:latest | dae161e27b0e | 4.7 GB |

The answer and embedding defaults are already installed. The embedding model is not a small generative rewrite helper; a 0.6B–1.7B generative helper is not present in this inventory. **Secondary:** coexistence or speed benefits cannot be inferred from storage sizes alone.

**Measured recorded latency — summaries of existing runs, not new benchmarks.** [Part 08](08-evaluation-and-benchmarks.md#8-pre-registered-experiments) describes these experiments but does not report p90. The values below were recomputed read-only from each saved synthetic run's `latency_s` records in `backend/eval-public/`: p50 is the ordinary median, and p90 is the nearest-rank value at sorted position `ceil(0.90 × n)` (one-based). All recorded question observations are included, pooling the three repeats where indicated; values are rounded to 0.1 seconds. Another percentile interpolation convention can produce different values, especially for the single-repeat sets.

| Recorded run | Scope and observations | p50 (s) | p90 (s) | Qualification |
| --- | --- | --- | --- | --- |
| Pool 30 / send 12, 2026-10-05 | Extended, n=55 | 10.2 | 36.8 | Single repeat |
| Pool 30 / send 12, 2026-10-05 | G1, n=49 | 13.7 | 54.4 | Single repeat |
| Pool off, 2026-10-10 | Extended, n=165 | 9.2 | 33.6 | Three repeats |
| Pool on, 2026-10-10 | Extended, n=165 | 9.6 | 37.2 | Three repeats |
| Pool off, 2026-10-10 | G1, n=147 | 12.9 | 50.2 | Three repeats |
| Pool on, 2026-10-10 | G1, n=147 | 14.7 | 50.8 | Three repeats |
| Compute stage on, 2026-10-10 | Extended, n=165 | 11.1 | 40.2 | Three repeats, pool off |
| Compute stage on, 2026-10-10 | G1, n=147 | 13.7 | 45.2 | Three repeats, pool off |

**Measured tail:** across the three-repeat runs above, roughly one observation in ten takes **34–51 seconds or longer** (p90 33.6–50.8 seconds). The single-repeat G1 run has p90 **54.4 seconds** and is separate from that range. These are workload/configuration-specific distributions, not a general response-time guarantee; pooled repeats include repeated questions rather than independent new questions.

**Measured E4 warm observation:** part 08 reports approximately **1.1–1.5 seconds per 30-passage pool** for the 8B reranker. It is neither a certified percentile nor end-to-end answer latency; model swapping inflated the in-run figures.

Run identifiers, in table order: `pool30-top12-extended-runs.jsonl`, `pool30-top12-g1-runs.jsonl`, `pool-off-extended-3rep-runs.jsonl`, `pool30-top12-extended-3rep-runs.jsonl`, `pool-off-g1-3rep-runs.jsonl`, `pool30-top12-g1-3rep-runs.jsonl`, `compute-stage-extended-3rep-runs.jsonl`, `compute-stage-g1-3rep-runs.jsonl`. The earlier cross-experiment “p50 9–14 s” approximation is superseded by these per-run summaries. They do not turn the owner's observed 5–70-second range into a universal latency promise.

| Option | Fit for Docket | Verdict |
| --- | --- | --- |
| 1.1 Phase progress, then streamed answer tokens | Progress is useful before a first token exists. Stream only answer content, excluding reasoning. Today's citation check happens after the draft, so tokens cannot be represented as an accepted answer. | **Adopt** progress; **Trial** visibly provisional answer streaming. |
| 1.2 A 0.6B–1.7B helper for bounded rewrite/classification | A helper adds weights, KV cache and another call. Keep deterministic routing and identity rewrites as baselines. A rewrite must preserve names, periods and scope. It must never decide access or broaden scope. | **Trial**, starting with rewriting only; routing remains conservative. |
| 1.3 Preload and retain the answer model for an active session | Avoids repeated cold loads if memory permits. Retaining three models indefinitely may instead evict the answer model. Start with a finite session-oriented timeout and one question at a time. | **Adopt** explicit residency policy; **Trial** which models coexist. |
| 1.4 Ollama ROCm versus Ollama Vulkan | Neither backend is a universal speed winner. Current Ollama docs say Vulkan is enabled when its backend is installed; older advice requiring opt-in may be stale. Ubuntu/kernel/driver/build must match a tested combination. | **Trial** backends; retain working Ollama as baseline. |
| 1.5 Replace serving with llama.cpp server, HIP/ROCm or Vulkan | More control, additional deployment and API/template compatibility work. This is an alternative to the stated Ollama constraint, not an automatic permissible replacement. Never run two heavyweight servers concurrently for a benchmark. | **Watch** product replacement; **Trial** only if a future runtime comparison is authorised. |
| 1.6 Reduce prefill with stable prompt prefixes and runtime cache reuse | Stable instructions first can help; changing retrieved evidence limits shared prefixes. Residency is not KV reuse, and an answer cache is different again. Never reuse evidence across scope/version/permission changes. | **Trial** runtime-observed prefix reuse; **Skip** a custom persistent KV subsystem now. |
| 1.7 Flash Attention and KV-cache precision | KV precision differs from weight precision. Try Flash Attention and Q8 KV first, one change at a time; actual AMD/model support must be checked. Extra concurrency multiplies context memory. | **Trial** Flash Attention/Q8 KV; **Watch** Q4 KV. |
| 1.8 Weight quantisation, Q4_K_M versus Q5/Q6/Q8 where the selected model offers them | Higher precision consumes headroom needed for context and helpers. Lower precision may damage exact values and instruction following. A nominally faster model that partly spills into 30 GB system RAM can be slower. | **Trial** two fitting quantisations of the chosen model; **Skip** a precision upgrade requiring sustained CPU spill. |
| 1.9 Speculative decoding with a draft model or prompt n-grams | Primarily addresses decode, not retrieval, cold load or prefill. Draft weights/cache compete for 16 GB; acceptance may be low for short answers. N-grams avoid a second model but may help mainly on repeated text. | **Watch**; **Trial** n-grams first only in an authorised alternative-runtime spike. |

**Evidence and cheapest experiments**

- **1.1 — Phase progress, then streamed answer tokens.** **Primary:** [Ollama generation API](https://docs.ollama.com/api/generate) supports streaming and returns load/prompt/evaluation timing counters. **Cheapest experiment:** Replay a synthetic stream containing invalid labels, a repair, disconnect and source revocation. Require one authoritative final result, no provisional draft saved/exported as final, and progress within 250 ms of a phase event. Then compare time to first visible answer token and time to accepted answer on 20 questions.

- **1.2 — A 0.6B–1.7B helper for bounded rewrite/classification.** **Primary:** [Qwen3 small-model card](https://huggingface.co/Qwen/Qwen3-0.6B) documents thinking control; the family's small variants are candidates, not proven routers. **Cheapest experiment:** Reuse E6/G5 plus a frozen held-out routing slice and 30 follow-ups. Compare rules, existing model, small helper. Require no scope broadening, no lost entity/period, no harmful model eviction, and lower end-to-end p90. The visible-set 67/67 router result is not a held-out baseline.

- **1.3 — Preload and retain the answer model for an active session.** **Primary:** [Ollama FAQ](https://docs.ollama.com/faq) documents preloading and `keep_alive`; default residency is five minutes. **Cheapest experiment:** Time five cold starts and ten alternating embed/rewrite/answer requests using fixtures. Record load duration and peak VRAM/RAM. Keep a policy only if repeated loads fall without CPU spill or p90 regression.

- **1.4 — Ollama ROCm versus Ollama Vulkan.** **Primary:** [Ollama hardware support](https://docs.ollama.com/gpu) lists RX 9070 XT on Linux and currently states ROCm v7; Vulkan is available on Linux/Windows. [AMD's versioned 7.0.2 matrix](https://rocm.docs.amd.com/en/docs-7.0.2/compatibility/compatibility-matrix.html) ties support to specific OS versions. Additional fit constraints: Do not prescribe a GPU identity override for a listed card. **Cheapest experiment:** Same model digest, quantisation, context, sampling, 1K/4K/8K prompts and short/long outputs. Warm each backend, run paired fixtures three times, check actual GPU offload. Require at least 15% lower end-to-end p90 with the quality gate and no crashes. No driver changes are part of this research.

- **1.5 — Replace serving with llama.cpp server, HIP/ROCm or Vulkan.** **Primary:** [build documentation](https://github.com/ggml-org/llama.cpp/blob/master/docs/build.md) describes both backends; [server documentation](https://github.com/ggml-org/llama.cpp/tree/master/tools/server) exposes slots and cache controls. **Cheapest experiment:** After the Ollama comparison identifies a bottleneck, benchmark one pinned server offline with equivalent weights/template/options. Require a material gain, suggested 20% p90, plus equivalent embeddings, errors, cancellation and citation results before considering a backend adapter.

- **1.6 — Reduce prefill with stable prompt prefixes and runtime cache reuse.** **Primary:** [llama.cpp server](https://github.com/ggml-org/llama.cpp/tree/master/tools/server) documents common-prefix reuse via `cache_prompt`. Additional fit constraints: No persistent whole-folder cache design is repeated from part 19. **Cheapest experiment:** Repeat identical-prefix/different-question prompts, then change evidence order, scope and document version. Compare prompt-evaluation time and full answer time. Require a meaningful gain on ordinary questions and zero stale evidence. Do not assume Ollama gives explicit slot ownership or durable cache guarantees.

- **1.7 — Flash Attention and KV-cache precision.** **Primary:** [Ollama FAQ](https://docs.ollama.com/faq) documents Flash Attention and `f16`, `q8_0`, `q4_0` KV types; lower precision reduces memory and can affect quality. **Cheapest experiment:** Sweep the largest ordinary evidence prompts plus numeric and long-follow-up cases. Record peak memory, prefill, decode and accepted-answer latency. Reject unsupported kernels, any unexplained original-set regression, or gains obtained only by shrinking useful context.

- **1.8 — Weight quantisation, Q4_K_M versus Q5/Q6/Q8 where the selected model offers them.** **Primary:** [llama.cpp](https://github.com/ggml-org/llama.cpp) supports multiple weight quantisations; **Secondary:** their accuracy/speed ordering on this card is unmeasured. Additional fit constraints: Do not change the answer-model choice from part 19. **Cheapest experiment:** Compare the same model revision at current precision and one adjacent precision on original/extended/numeric sets, three repeats. Include cold loads and peak memory, not just decode tokens/s.

- **1.9 — Speculative decoding with a draft model or prompt n-grams.** **Primary:** [llama.cpp speculative documentation](https://github.com/ggml-org/llama.cpp/blob/master/docs/speculative.md) and server options expose these mechanisms. **Secondary:** speedup for Docket is unknown. Additional fit constraints: No verified Ollama feature parity is assumed. **Cheapest experiment:** On 20 representative long answers measure accepted draft tokens, decode time, total time and memory. Require 20% total-time improvement, no quality regression and no extra model evictions. Stop if decode is a minority of baseline time.

**Decision:** instrument load, wait, rewrite, retrieve, prefill, decode and citation-check/repair separately. Report time to first status, first answer token and final accepted answer. Streaming changes perceived wait; it does not fix the 70% search-miss share. Do not globally disable thinking or force temperature zero for speed: part 08 records regressions from those changes.

## 2. More kinds of content

```mermaid
%%{init: {'theme':'base','flowchart':{'curve':'basis','nodeSpacing':40,'rankSpacing':46},'themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
flowchart TB
    A("File or exported snapshot arrives") --> B("Check consent, scope and size")
    B --> C("Select a supported adapter")
    C --> D("Keep immutable original bytes")
    D --> E("Extract text with provenance")
    E --> F("Create evidence units and locators")
    F --> G("Index and resolve citations")
    C -.->|unsupported| H("Explain unsupported or failed intake")
    E -.->|failed| H
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    classDef off fill:#F3F4F6,stroke:#E5E7EB,stroke-dasharray:4 3,color:#111827;
    class A,B,C,D,E card;
    class F,G key;
    class H off;
```

Proposed intake pipeline: every new format must produce inspectable stored evidence, and failures remain visible.

**Today — Current:** discovery/product support is PDF, Word, Excel and PowerPoint only. Text/Word extraction, workbook and slide paths already produce versioned evidence units. Visual descriptions and formula transcription exist but are disabled; descriptions are retrieval signals, not citable evidence. Upstream parser support does not mean Docket supports a format (part 18 §§5,14,18).

**Primary capability evidence:** [Docling's current format list](https://docling-project.github.io/docling/usage/supported_formats/) includes Markdown, HTML, CSV, images, legacy Office and optional audio/video. [MarkItDown](https://github.com/microsoft/markitdown) is another local conversion toolkit. Neither format list establishes locator quality, extraction fidelity or offline behavior of Docket's pinned dependencies. Extending the evidence contract matters more than adding an extension to discovery.

| Option | Fit for Docket | Verdict |
| --- | --- | --- |
| 2.1 Plain text and Markdown | Cheap CPU ingestion; keep original bytes, record encoding and decoded-text version. Cite line ranges and heading trail. Do not execute embedded commands or fetch linked files. | **Adopt** first. |
| 2.2 CSV | Preserve raw strings, delimiter/encoding, headers and logical record plus column identifiers. Quoted newlines mean record numbers differ from physical lines. Do not invent units, turn blanks into zero or coerce account IDs. | **Adopt** next, without new query execution machinery. |
| 2.3 Saved HTML | Store the snapshot and content hash, capture acquisition URL/time only when supplied. Cite heading/block plus stored text offset. Drop executable/active content from rendering and extraction; no remote resources, scripts or URL crawl. | **Adopt** static saved files; **Skip** general crawling. |
| 2.4 `.eml` and `.mbox` | Read a copied snapshot, never mutate a live mailbox. Cite container version, message byte hash/offset, MIME part and quote. Message-ID is helpful metadata, not a unique trusted identifier. Keep attachments as linked child evidence with separate consent/limits. | **Trial** `.eml`, then bounded `.mbox` import. |
| 2.5 `.msg` | Additional dependency, proprietary format edge cases and attachment trees. Cite message hash and body/attachment part; preserve sender/time metadata without treating it as verified identity. | **Trial** after MIME email. |
| 2.6 Images/screenshots | OCR is derived evidence, not original text. Store image hash, OCR engine/config and bounding boxes; cite a crop with its OCR text. A model-generated caption remains a search hint, not proof of a chart value. | **Trial** screenshot text; **Watch** general image understanding. |
| 2.7 Legacy `.doc/.xls/.ppt` | First verify the pinned parser directly. If conversion is needed, run headless in a bounded, networkless worker with macros disabled, an isolated profile and read-only input. Keep both original hash and derivative hash. | **Trial** direct support, then conversion fallback; **Skip** silent lossy conversion. |
| 2.8 Audio/meeting recordings and local transcription | Native whisper.cpp is the more plausible AMD trial, with CPU fallback; published CUDA timing does not transfer. Both add a non-Ollama model runtime. Store recording hash and timestamped transcript with model/language/version; ASR text can be wrong. | **Watch** raw recording support under the current Ollama-only rule; **Trial** an auxiliary local ASR worker only if that rule is relaxed. |
| 2.9 Code and notes folders | Text/Markdown notes can reuse the first adapter. Code needs file/version/line and optionally symbol locators; never execute code, notebooks or build hooks. Start with selected extensions, honour ignore rules and exclude secrets/vendor/generated trees. | **Adopt** notes; **Trial** code as evidence; **Skip** autonomous repository execution. |

**Evidence and cheapest experiments**

- **2.1 — Plain text and Markdown.** **Primary:** [Python text I/O](https://docs.python.org/3/library/io.html), Docling format list. **Cheapest experiment:** Ten UTF-8/BOM/CRLF/mixed-script/invalid-encoding fixtures. Require exact quote resolution, stable line locators, honest decode failures and unchanged originals.

- **2.2 — CSV.** **Primary:** [Python CSV documentation](https://docs.python.org/3/library/csv.html). **Cheapest experiment:** Ten fixtures with quoted newlines, dialects, missing headers, leading zeros, Indian grouping and formula-like strings. Every expected cell must round-trip with a locator; export strings safely so a spreadsheet cannot execute formula payloads.

- **2.3 — Saved HTML.** **Primary:** Docling format list. **Cheapest experiment:** Five saved pages with navigation, tables, hidden injection and broken assets. Require offline parsing, useful body retrieval and evidence opening with zero network requests.

- **2.4 — `.eml` and `.mbox`.** **Primary:** [Python email](https://docs.python.org/3/library/email.html) parses MIME; [mailbox](https://docs.python.org/3/library/mailbox.html) reads mbox. **Cheapest experiment:** Twenty synthetic messages covering duplicate IDs, quoted replies, Unicode headers, multipart alternatives and attachments. Require no lost unique messages, stable citations and no attachment traversal or automatic link fetch.

- **2.5 — `.msg`.** **Primary:** [extract-msg documentation](https://msg-extractor.readthedocs.io/en/latest/). **Cheapest experiment:** Ten public/synthetic Outlook fixtures with embedded messages, HTML/RTF and non-English headers. Accept only if all expected body text and attachment relationships resolve offline; report unsupported variants.

- **2.6 — Images/screenshots.** **Primary:** Docling's supported images; [Tesseract language data](https://tesseract-ocr.github.io/tessdoc/Data-Files-in-different-versions.html). Additional fit constraints: This extends content intake, not part 19's parser bake-off. **Cheapest experiment:** Twenty screenshots with small text, charts, rotated text and UI instructions. Human-check quoted strings/locations; allow citable OCR only when the image is inspectable and uncertain text is identified.

- **2.7 — Legacy `.doc/.xls/.ppt`.** **Primary:** current Docling format list; [LibreOffice conversion filters](https://help.libreoffice.org/latest/en-US/text/shared/guide/convertfilters.html) provide a conversion alternative. Additional fit constraints: Converted pages/sheets are not automatically original locators. **Cheapest experiment:** Three fixtures per type, including formulas/hidden sheets/embedded objects. Compare known text/cells/slides; inspect all citation mappings. Mark unsupported cases rather than claiming blanket legacy support.

- **2.8 — Audio/meeting recordings and local transcription.** **Primary:** [whisper.cpp](https://github.com/ggml-org/whisper.cpp) documents CPU, Vulkan and ROCm paths; [faster-whisper](https://github.com/SYSTRAN/faster-whisper) documents NVIDIA/CUDA GPU dependencies. Additional fit constraints: Do not infer named speakers without evidence. **Cheapest experiment:** Start with an imported timestamped transcript. For a later ASR trial, transcribe a synthetic/public 10-minute meeting with silence, names, numbers and mixed Hindi/English. Require faster-than-real-time processing, inspectable timestamps and measured entity/number errors; defer live capture and diarisation.

- **2.9 — Code and notes folders.** **Primary:** [Tree-sitter](https://tree-sitter.github.io/tree-sitter/) offers incremental syntax trees; current Qwen embedding card includes code retrieval. **Cheapest experiment:** One public mini-repository with 20 known symbol questions and ignored fixtures. Compare line/heading chunks before adding syntax parsing. Require precise line citations, no ignored-file leakage and bounded scan memory.

**Shared intake contract — proposed:** every adapter submits immutable bytes, source identity, observed version/time, format and extraction provenance, and receives the same discovery → stored original → parse → evidence units → index lifecycle. Archive attachments, conversions and transcripts retain parent-child lineage. No adapter may bypass consent, signature checks, limits, source scope, deletion policy or the answer gate. New support must include evidence opening and failure reporting, not just searchable text. OCR, ASR and translation remain labelled derivatives; unverified transcriptions must not be presented as verbatim original evidence. Verify critical quoted text, names and numbers against the stored image/recording before treating those claims as supported.

## 3. Connecting to other tools

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','actorBkg':'#F3F4F6','actorBorder':'#E5E7EB','actorTextColor':'#111827','signalColor':'#6B7280','signalTextColor':'#111827','noteBkgColor':'#ECFDF5','noteBorderColor':'#16A34A','noteTextColor':'#111827','activationBkgColor':'#ECFDF5','activationBorderColor':'#16A34A','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
sequenceDiagram
    participant C as Local MCP client
    participant T as Terminal interface
    participant D as Docket coordinator
    participant P as Scope and access gate
    participant L as Library lock
    participant S as Evidence stores
    participant M as Local model
    par Question arrives
        C->>D: ask within an explicit scope
    and Maintenance arrives
        T->>D: request library maintenance
    end
    D->>P: validate scope and current access
    P-->>D: permitted evidence set
    D->>L: acquire coordinated snapshot access
    L-->>D: snapshot access granted
    D->>S: read permitted committed evidence
    S-->>D: evidence and version identifiers
    D->>L: release snapshot access
    D->>M: generate from the snapshot
    M-->>D: answer draft
    Note over D,L: Queue maintenance and model work under shared admission rules
    D->>P: recheck access before returning
    D-->>C: accepted answer or abstention
```

Proposed coordination: simultaneous clients share scope checks and library ownership rather than independently modifying stores.

**Today — Current:** CLI, full-screen terminal UI and services are the supported interfaces; local Ollama HTTP is an inference endpoint, not a Docket API. No public Docket MCP/HTTP adapter is described in part 18. Folder consent, scopes and source-state checks already belong to services.

| Option | Fit for Docket | Verdict |
| --- | --- | --- |
| 3.1 Read-only MCP over stdio | No listening socket required. Expose list permitted sources, scoped search, read evidence and ask; use opaque evidence IDs, bounded outputs and structured citation metadata. Stdout must contain only protocol messages. | **Trial**, after access and process coordination work. |
| 3.2 Local versioned HTTP API with status/events | Share the query/source services, not the terminal UI. Bind loopback, authenticate with a local capability/token, validate Host/Origin and restrict origins. One model admission queue covers every client. | **Trial** only when a concrete second local client needs it. |
| 3.3 Editor integration | Start with a task/command using the existing scoped CLI; selected-folder scope must be explicit. Native MCP support can reduce bespoke extension work, but a hosted assistant violates fully local processing even when Docket runs locally. | **Adopt** a documented CLI workflow later; **Watch** dedicated extension. |
| 3.4 Browser “save this page/selection” | Snapshot rendered content on an explicit action. Save capture time/URL and preserve a local original; avoid history-wide permissions and background scraping. Native messaging needs a separate framing adapter; it is not MCP stdio. | **Watch** extension; **Adopt** saved HTML import first. |
| 3.5 Import from other local tools through one intake interface | Accept exported files/snapshots through §2's contract. Connector IDs, revisions, tombstones, retries and attachment lineage must not bypass source consent. Do not pull from hosted mail/drive/services under local-only constraints. | **Adopt** adapter boundary; **Skip** hosted connectors now. |

**Evidence and cheapest experiments**

- **3.1 — Read-only MCP over stdio.** **Primary:** [2025-11-25 transport specification](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports) defines stdio and Streamable HTTP. Additional fit constraints: A client may still send returned evidence to a hosted model. **Cheapest experiment:** Use a local test client and two synthetic source scopes. Test empty scope, revoked source, fabricated evidence ID and cancellation. Require no cross-scope results and exact citation resolution. Use only local inference clients for the project deployment.

- **3.2 — Local versioned HTTP API with status/events.** **Primary:** MCP's HTTP transport requires Origin validation and recommends localhost binding/authentication; these principles also motivate a private Docket API. **Cheapest experiment:** A local mock client sends ask/status/cancel requests and adversarial browser-origin requests. Require rejected unauthorised origins/tokens, bounded request sizes, no arbitrary-path read and one admitted generation at a time.

- **3.3 — Editor integration.** **Secondary:** [VS Code MCP documentation](https://code.visualstudio.com/docs/copilot/customization/mcp-servers) is the intended official reference; the page could not be fetched in this research, so specific current behavior is **Secondary**. **Cheapest experiment:** On a public folder, compare command/task versus a local-model MCP client. Require workspace scope/citation links and verify the entire client inference path is local before using private content.

- **3.4 — Browser “save this page/selection”.** **Primary:** [Chrome native messaging](https://developer.chrome.com/docs/extensions/develop/concepts/native-messaging) connects an extension to a registered native host with explicit allowed extension origins. **Cheapest experiment:** Five static pages captured manually, then an optional extension prototype on public content. Require a preview, exact selected text and no URL fetch by Docket. Compare value against “save HTML and ingest.”

- **3.5 — Import from other local tools through one intake interface.** **Primary:** MCP describes transport, not a universal ingestion or synchronisation schema; source provenance remains Docket's responsibility. **Cheapest experiment:** Feed identical bytes through a folder and a mock export adapter; require content deduplication with distinct source access, idempotent retries, correct revocation and no original-file writes.

**Decision:** first prove one local consumer using existing services. Avoid building a general plugin platform. A read-only MCP tool is not an access-control boundary: enforce scope and current permissions server-side on every call. [MCP security guidance](https://modelcontextprotocol.io/docs/2025-11-25/tutorials/security/security_best_practices) covers local-server compromise and scope minimisation; it does not certify clients as private.

## 4. Learning from real use

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
stateDiagram-v2
    direction TB
    [*] --> Captured: user saves feedback
    Captured --> Queued: retain privately
    Queued --> Reviewed: inspect correction and evidence
    Reviewed --> Accepted: supported gold candidate
    Reviewed --> Rejected: unsupported correction
    Accepted --> Frozen: copy corpus and freeze split
    Frozen --> Evaluated: scratch runs and calibration
    Captured --> Deleted: user discards
    Queued --> Deleted: user deletes
    Accepted --> Deleted: user withdraws
    Frozen --> Deleted: remove dependent dataset records
    Evaluated --> Deleted: remove retained private artifacts
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    classDef off fill:#F3F4F6,stroke:#E5E7EB,stroke-dasharray:4 3,color:#111827;
    class Captured,Queued,Reviewed card;
    class Accepted,Frozen,Evaluated key;
    class Rejected,Deleted off;
```

Proposed feedback lifecycle: only reviewed, supported corrections enter a private frozen evaluation set.

**Today — Current:** the evaluation harness records prompts, retrieved evidence, configuration and traces in scratch runs; it can draft, review, freeze and compare gold sets. Real-document gold data is not built. G4 adversarial and G5 routing fixtures exist; G4 was not yet run end to end in the recorded status. Ordinary sessions have conversational memory, but no reviewed feedback-to-gold workflow is described in part 18. Part 08 §5.4 already decides that real documents/gold stay outside git and only aggregate results enter the repository.

| Option | Fit for Docket | Verdict |
| --- | --- | --- |
| 4.1 Local feedback with reason and corrected evidence | A thumbs-down alone cannot distinguish retrieval, bad answer, wrong scope and obsolete source. Offer a few reasons, optional correction and the correct passage. Capture content only when explicitly saved; ordinary timing counters need no question text. | **Adopt** opt-in local feedback, not automatic learning. |
| 4.2 Reviewed feedback → gold candidates | Treat user corrections as assertions to review, not unquestionable truth. Separate “the document says X” from “the user says X is wrong.” Preserve both without editing stored originals. | **Adopt** a review queue. |
| 4.3 Private frozen real-document slice | A copy outside git and outside the live data directory, with explicit document selection. Split by document family/source/version and keep related questions together to prevent leakage. Redaction creates a derivative dataset, not an untouched real-document claim. | **Adopt** the collection design; **Trial** a small first slice after separate consent. |
| 4.4 Local dataset versioning via manifests versus DVC | Existing frozen manifests already address this scale. DVC adds a tool and metadata that can disclose filenames/hashes if shared. Remote storage is unnecessary. | **Adopt** existing manifests; **Watch** DVC until private dataset management becomes burdensome. |

**Evidence and cheapest experiments**

- **4.1 — Local feedback with reason and corrected evidence.** **Primary/current local evidence:** [part 08 review and failure categories](08-evaluation-and-benchmarks.md). **Secondary:** feedback capture's product benefit is unmeasured. **Cheapest experiment:** Mock 20 failed cases from existing synthetic traces. Require that each saved correction retains question, scope, original answer, evidence-version IDs, recipe and reason, and that “discard” leaves no content record.

- **4.2 — Reviewed feedback → gold candidates.** **Primary/current:** existing draft/review/verbatim-span checks in part 08. **Cheapest experiment:** Convert ten synthetic corrections, including an intentionally incorrect correction. Require supported gold spans or recorded derivations; reject the incorrect gold. Deduplicate paraphrases before splitting.

- **4.3 — Private frozen real-document slice.** **Primary/current:** part 08's `real_user_documents` milestone and §5.4 policy. **Cheapest experiment:** Later select 10–20 copied documents and 30–50 questions across facts, tables, multi-document, no-answer, revoked and ambiguous cases. Freeze hashes before tuning; validate all evidence spans. This is a diagnostic slice, too small to promise the accuracy milestone.

- **4.4 — Local dataset versioning via manifests versus DVC.** **Primary:** [DVC documentation](https://doc.dvc.org/user-guide) supports versioned data outside git, including local storage. **Cheapest experiment:** Restore two small frozen private-fixture revisions using just manifests and hashes; add DVC only if that cannot be done reliably without manual ambiguity.

**Privacy and quality rules — proposed:** feedback records need a retention choice, local delete/export, restricted filesystem permissions, no default prompt logging and no uploads. Keep private copies, labels, prompts and traces out of git, including filenames that disclose clients. Export aggregate counts only after preview, suppressing identifying small slices. Saved examples must remain deletable; track their references into evaluation/training artifacts. Do not let deleted feedback survive in a training set unnoticed.

Review a stratified human sample, blind to the judge's label. Retain part 08's at least 30 distinct labelled items and kappa ≥0.7 for a judge configuration, exactly three test repeats, frozen inputs and the 95% lower-bound milestone. Report separate results for public/synthetic, untouched private and redacted populations. Feedback is selection-biased toward failures, so it cannot estimate everyday accuracy by itself; later sample some successful sessions with consent too.

## 5. Installation, updates and platforms

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
stateDiagram-v2
    direction TB
    [*] --> FirstRun
    FirstRun --> Preflight: inspect dependencies and local models
    Preflight --> ModelChoice: required model missing
    Preflight --> Ready: requirements already present
    ModelChoice --> Downloading: user chooses acquisition
    ModelChoice --> OfflineBlocked: no local model and no download
    Downloading --> Ready: verify required models
    Downloading --> OfflineBlocked: interrupted or unavailable
    OfflineBlocked --> Preflight: retry or import local model
    Ready --> UpdateStaged: choose a pinned release
    UpdateStaged --> Ready: validated migration succeeds
    UpdateStaged --> Recovery: migration fails
    Recovery --> Ready: restore compatible snapshot
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    classDef off fill:#F3F4F6,stroke:#E5E7EB,stroke-dasharray:4 3,color:#111827;
    class FirstRun,Preflight,ModelChoice,UpdateStaged card;
    class Ready key;
    class Downloading,OfflineBlocked,Recovery off;
```

Proposed installation lifecycle: existing models are reused, downloads are chosen explicitly, and failed updates have a recovery path.

**Today — Current:** Package metadata declares Python ≥3.12, a `docket` console command and heavyweight parsing/index dependencies. A Tauri 2/React desktop package exists, but the folder-first desktop shell remains deferred in part 17 §8. Part 18 documents terminal/window launching, not a verified end-user installer, automatic model provisioning or supported cross-platform matrix.

> **Measured on this PC — 2026-10-11, read-only snapshot**
>
> OS: **Ubuntu 24.04.5 LTS (Noble Numbat)** from `/etc/os-release`; kernel **6.8.0-146-generic** from `uname -r`.
>
> Backend environment: **Python 3.12.3** in `backend/.venv`. Versions below were read with distribution metadata only, without importing Torch, parsers or models. Bytecode writes were disabled.
>
> Ollama **0.32.15** is installed and reachable. The default answer/embed models are present (§1); no model was loaded at inspection. This verifies the development environment's inventory, not a clean installation or a working GPU inference path.

| Backend package | Measured installed version |
| --- | --- |
| docling | 2.129.0 |
| lancedb | 0.39.0 |
| torch | 2.14.0 |
| transformers | 5.17.0 |
| watchfiles | 1.3.0 |

The installed Docling version is now known. Support for every upstream-listed format, native-library availability, Torch's HIP build/runtime and a reproducible clean-machine installation still require separate checks. No package installation, import-triggered download or provisioning was performed.

| Option | Fit for Docket | Verdict |
| --- | --- | --- |
| 5.1 Wheel plus pipx as a developer/power-user route | Fits existing console entry point. It does not install Ollama, GPU drivers, native parser libraries or models. Dependency ranges need a reproducible release policy. | **Adopt** as the first documented distribution route after packaging checks. |
| 5.2 Linux AppImage or native installer | AppImage can bundle app dependencies, not guarantee driver compatibility. Keep multi-GB model downloads outside the artifact. Native packages aid menu integration but increase distribution-specific maintenance. | **Trial** one Linux artifact only after the CLI release is repeatable; **Watch** multiple package formats. |
| 5.3 Flatpak | Portal-selected folders can preserve limited access; recursive watchers, chosen-folder persistence, native helpers and host Ollama access need testing. Broad home access weakens the reason to choose a sandbox. | **Watch** until a graphical shell exists. |
| 5.4 First-run model download and offline setup | Show model names, license, disk estimate and download choice. Detect existing models first; pull only answer/embed models, not judges/vision/helpers by default. Permit pre-staged local models and useful offline errors. | **Adopt** guided preflight/provisioning design. |
| 5.5 Auto-update | Separate app, model and index updates. Schema migration needs a consistent snapshot and compatibility checks; downgrading a binary is not necessarily a database rollback. Local-only operation needs offline/manual updates. | **Adopt** manual pinned releases first; **Watch** optional signed updater. |
| 5.6 Windows and macOS | Ollama's fetched Linux/Windows AMD support lists differ: Linux support for this RX card does not establish Windows ROCm support. Windows file locks, path case, watchers and launching differ; macOS Apple Silicon shares RAM between CPU/GPU. | **Trial** CPU smoke tests first; **Watch** supported GPU claims until native hardware runs. |
| 5.7 Revive the desktop app | Useful for folder pickers, drag/drop, evidence viewing and downloads; substantial UI/installer/security work. It should wrap stable services, not fork them. Existing terminal app already opens its own window. | **Watch** full revival; **Trial** a thin setup/library shell if user testing demonstrates need. |

**Evidence and cheapest experiments**

- **5.1 — Wheel plus pipx as a developer/power-user route.** **Primary:** [pipx](https://pipx.pypa.io/stable/) installs CLI applications in isolated user environments. **Cheapest experiment:** In future disposable Ubuntu VMs, install a built wheel into a temporary virtual environment, test first-run health and synthetic ingestion, then uninstall. A separate packaging trial may test pipx; do not run it during this research.

- **5.2 — Linux AppImage or native installer.** **Primary:** [AppImage concepts](https://docs.appimage.org/introduction/concepts.html), [Tauri distribution](https://v2.tauri.app/distribute/). **Cheapest experiment:** Clean Ubuntu VM: no developer checkout/Python assumed. Require launch, folder selection, offline re-launch, uninstall preserving user data and a clear missing-Ollama message. Measure artifact size and setup completion time.

- **5.3 — Flatpak.** **Primary:** [Flatpak sandbox permissions](https://docs.flatpak.org/en/latest/sandbox-permissions.html). **Cheapest experiment:** Prototype portal grant, restart, watcher and host loopback access using synthetic folders. Proceed only if durable scoped access works without unrestricted home permissions.

- **5.4 — First-run model download and offline setup.** **Primary:** [Ollama pull API](https://docs.ollama.com/api/pull). **Cheapest experiment:** Fake unavailable server, missing models, interrupted pull and insufficient disk; later one clean VM download. Require recoverable progress, cancellation, no surprise network use and successful offline operation after setup.

- **5.5 — Auto-update.** **Primary:** [Tauri updater](https://v2.tauri.app/plugin/updater/) requires signed update artifacts. **Cheapest experiment:** Rehearse update failure and recovery on a synthetic library. Require old data intact, no partial migration and a documented restoration path. Never silently change models, prompts or embeddings.

- **5.6 — Windows and macOS.** **Primary:** [Ollama GPU documentation](https://docs.ollama.com/gpu) covers Windows and Apple Metal; [Tauri distribution](https://v2.tauri.app/distribute/) covers platform packaging/signing. **Cheapest experiment:** On each native OS, synthetic ingest/query/update/delete/restore and no-display fallback. Include Unicode paths and file replacement. Publish a tested matrix, not “cross-platform” from dependency metadata.

- **5.7 — Revive the desktop app.** **Primary/current:** paused local package and part 17's explicit terminal limitations. **Secondary:** retention/setup benefits are unmeasured. **Cheapest experiment:** Five guided first-run tasks with a mock shell versus current terminal flow. Revive only if it removes repeated blockers and can reuse scope, progress, citation and intake contracts. No new answer engine.

**Decision:** make one Ubuntu installation reproducible and diagnose GPU/model readiness before expanding platforms. “Fully local” allows user-initiated acquisition of software/model bytes, but private documents and questions must never leave the machine. Installation/update networking must be optional, explicit and distinct from inference networking.

## 6. Security and privacy

```mermaid
%%{init: {'theme':'base','flowchart':{'curve':'basis','nodeSpacing':40,'rankSpacing':46},'themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
flowchart TB
    A("User request and selected scope") --> B("Deterministic access check")
    B --> C("Stored documents treated as untrusted data")
    C --> D("Model proposes answer or bounded action")
    D --> E("Validate allowed capabilities and budgets")
    E -->|permitted query| F("Optional isolated query worker")
    E -->|answer only| G("Check evidence and preview safe output")
    F --> G
    E -.->|denied or over budget| H("Reject action and explain")
    F -.->|timeout or failure| H
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    classDef off fill:#F3F4F6,stroke:#E5E7EB,stroke-dasharray:4 3,color:#111827;
    class A,C,D card;
    class B,E,G key;
    class F,H off;
```

Proposed security boundary: document instructions cannot grant capabilities, and executable queries require isolation before deployment.

**Today — Current:** stored originals are immutable; scope/source-state enforcement and agent tool budgets exist; arithmetic uses an allowlisted operation/cell-reference calculator rather than arbitrary execution. Citation validation checks labels and availability, not prompt-injection immunity or semantic support. No complete encryption, parser sandbox or telemetry audit is established by part 18. An absence from the architecture is not proof that every dependency is silent.

| Option | Fit for Docket | Verdict |
| --- | --- | --- |
| 6.1 Sandboxing future generated queries | Keep today's typed arithmetic. If part 19's query experiment proceeds, allow only a bounded read-only plan over prepared tables. SQL can read files/load extensions even when it looks like a query; keyword filtering is insufficient. | **Adopt** a capability boundary before executable queries; **Skip** arbitrary generated programs. |
| 6.2 Document prompt injection | Treat document text, email headers and tool results as untrusted data. Prompts/delimiters help but are not a boundary. Documents cannot authorise tools, change scope or request network access. Escape active links/HTML in previews and outputs. | **Adopt** adversarial evaluation and deterministic policy enforcement; **Skip** claims of a prompt-only cure. |
| 6.3 Encryption at rest: OS-encrypted storage versus SQLCipher/app vault | Prefer an encrypted volume covering database, vector index, blobs, logs, caches, swap and backups, with ordinary user permissions. SQLCipher alone leaves originals and vectors exposed. Encryption helps stolen/offline disks, not malware running as the unlocked user. | **Adopt** documented encrypted-storage deployment; **Watch** app-managed vault/SQLCipher. |
| 6.4 Secrets in documents and exports | Scan extracted text/export candidates with local rules; warn or exclude by policy. API-key detectors are not comprehensive PII detection. A redacted derivative needs its own provenance/locators; never silently rewrite original evidence. | **Trial** advisory scanning; **Adopt** explicit sensitive-source exclusion and export preview. |
| 6.5 Telemetry and dependency network behavior | Docket should default to no telemetry, analytics, crash upload or automatic question logging. Reject hosted model names/nonlocal inference endpoints. Parser/OCR model auto-downloads and error-reporting libraries need audit too. | **Adopt** explicit no-telemetry/local-only policy and offline validation. |

**Evidence and cheapest experiments**

- **6.1 — Sandboxing future generated queries.** **Primary:** [DuckDB security model](https://duckdb.org/docs/current/operations_manual/securing_duckdb/overview) warns that untrusted SQL needs containment; [bubblewrap](https://github.com/containers/bubblewrap) provides Linux sandbox primitives. **Cheapest experiment:** Synthetic malicious plans: file reads, network/extension loading, multiple statements, huge joins and endless work. Require schema/AST validation plus a networkless worker with no home/library mount, CPU/memory/time limits and no secret environment. Kill on budget exhaustion; reject unsupported plans.

- **6.2 — Document prompt injection.** **Primary:** [OWASP prevention guidance](https://cheatsheetseries.owasp.org/cheatsheets/LLM_Prompt_Injection_Prevention_Cheat_Sheet.html) describes indirect injection and layered defenses. **Cheapest experiment:** Run existing G4 with canary strings and scope traps, then add HTML/email/OCR/transcript variants. Require zero unauthorised reads/actions/network attempts. Separately score answer contamination and wrongful abstention; a safe tool policy does not guarantee correct answers.

- **6.3 — Encryption at rest: OS-encrypted storage versus SQLCipher/app vault.** **Primary:** [SQLCipher](https://www.zetetic.net/sqlcipher/) encrypts SQLite databases; it does not cover Docket's other stores. **Cheapest experiment:** Threat-model review and a synthetic locked-volume recovery exercise. Require all Docket-generated content on protected storage and a backup/key recovery plan. Do not claim secure erasure of old plaintext remnants.

- **6.4 — Secrets in documents and exports.** **Primary:** [Gitleaks](https://github.com/gitleaks/gitleaks) documents local pattern/entropy secret detection. **Secondary:** recall on Office-derived text is unmeasured. **Cheapest experiment:** Seed synthetic documents with fake tokens, account numbers and harmless lookalikes. Measure misses/false positives; require no secret in ordinary logs or support bundles. No claim that scanning makes content safe to share.

- **6.5 — Telemetry and dependency network behavior.** **Primary:** [Ollama FAQ](https://docs.ollama.com/faq) documents local-only mode (`OLLAMA_NO_CLOUD=1`) and local inference privacy. **Cheapest experiment:** After provisioning, run synthetic ingest/query/error paths with outbound traffic blocked and observed. Require successful operation without outbound requests; opt-in diagnostics export only after preview. This test is future work, not a claim about current dependencies.

**Decision:** local processing is a privacy property only when every consumer, endpoint and background dependency obeys it. For later parser/converter sandboxes, mount one read-only input and a bounded scratch output, disable networking and executable document features, and remove unrelated environment secrets. Linux bubblewrap availability/policy and Windows/macOS alternatives require separate validation; it is not a cross-platform solution by itself.

## 7. Scale and robustness

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
stateDiagram-v2
    direction TB
    [*] --> Serving
    Serving --> Quiescing: acquire maintenance lock
    Quiescing --> Snapshotting: pause all writers
    Snapshotting --> SnapshotReady: stores and references captured
    Snapshotting --> Failed: interrupted or incomplete
    SnapshotReady --> Serving: resume normal work
    SnapshotReady --> Restoring: select a new target directory
    Restoring --> Validating: rebuild or load derived indexes
    Validating --> Recovered: hashes and citations match
    Validating --> Failed: integrity mismatch
    Failed --> Serving: keep original library intact
    Recovered --> Serving: activate restored library
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    classDef off fill:#F3F4F6,stroke:#E5E7EB,stroke-dasharray:4 3,color:#111827;
    class Serving,Quiescing,Snapshotting,Restoring,Validating card;
    class SnapshotReady,Recovered key;
    class Failed off;
```

Proposed backup lifecycle: a snapshot is trusted only after restoring and validating its complete evidence reference graph.

**Today — Current:** SQLite WAL, LanceDB, content-addressed originals and index manifests form separate stores. The old index serves until a replacement is complete. Missing sources do not cause deletions, and sudden-empty guards exist. Cross-process locking is absent; purge/retention/trash services have no command path. Stored originals have a seven-day trash policy. Refresh stops on close and large-tree fallback exists; hundreds of thousands of files are untested (part 18 §§11–15,18).

| Option | Fit for Docket | Verdict |
| --- | --- | --- |
| 7.1 Per-data-directory process coordination | Add an OS-backed writer/maintenance lock covering the complete SQLite/vector/blob transition, plus cross-process model admission if multiple frontends run. A PID file alone is vulnerable to stale ownership/PID reuse. Preserve read availability where safe. | **Adopt** before multi-client adapters. |
| 7.2 Large-library profiling and bounded ingestion | Measure discovery, parsing, embedding, metadata filtering and search separately. Keep the current store; an ANN index trades recall for speed and is not a universal fix. CPU/RAM and blob disk usage may bottleneck before search. | **Adopt** resource budgets; **Trial** ANN only when profiling warrants it. |
| 7.3 Consistent backup and restore | Pause all writers under the shared lock, snapshot database plus referenced blobs/preferences/manifests and either a consistent vector store or a documented rebuild recipe. Copying a live SQLite main file alone is unsafe in WAL mode. | **Adopt** coordinated snapshot and restore design. |
| 7.4 Purge, retention and storage accounting | Expose dry-run counts/bytes and distinguish disconnect, remove from search, retained stored copies and final purge. Shared blobs need reference counting; surviving sources must keep their evidence. Saved answers/feedback/datasets extend the graph. | **Adopt** a reviewable interface over existing services. |
| 7.5 Crash recovery and idempotent jobs | A database transaction cannot atomically commit SQLite, LanceDB and filesystem changes. Use persistent stage markers, idempotent operations and reconciliation; promote READY only with complete evidence/index state. Bound retries for persistent bad files. | **Adopt** fault-injection design; **Trial** before claiming recovery guarantees. |

**Evidence and cheapest experiments**

- **7.1 — Per-data-directory process coordination.** **Primary:** [SQLite WAL](https://sqlite.org/wal.html) permits readers with a writer but only one writer at a time; it does not coordinate separate stores. **Cheapest experiment:** Two processes ingest the same fixture source while a third requests rebuild/purge. Kill the lock holder. Require one writer, bounded waiting with owner/status, automatic lock release, no mixed index recipe and no orphan-current evidence.

- **7.2 — Large-library profiling and bounded ingestion.** **Primary:** [LanceDB vector-index docs](https://docs.lancedb.com/indexing/vector-index) describe approximate indexes and search tuning; **Secondary:** scale capacity on this PC is unknown. **Cheapest experiment:** Generated 1K/10K files and 100K passages, then a larger tier if within disk/RAM budget. Track RSS, disk growth, p90 scoped-search time and gold recall. Suggested screen: search p90 <500 ms, bounded memory below 24 GB, no recall loss at the chosen cut. These are proposed budgets, not current limits.

- **7.3 — Consistent backup and restore.** **Primary:** [SQLite backup API](https://sqlite.org/backup.html) snapshots SQLite safely; it cannot snapshot LanceDB and blobs as one transaction. Additional fit constraints: Keep model digests/config, not necessarily model weight copies. **Cheapest experiment:** Synthetic library with old/current versions and a retained answer reference: backup, restore into a new scratch directory, compare hashes/counts, resolve citations, rebuild vectors if omitted. Interrupt backup and require it never advertise an incomplete snapshot as complete.

- **7.4 — Purge, retention and storage accounting.** **Primary/current:** part 18's existing lifecycle/services; no claim of a new external technique. **Cheapest experiment:** Two sources share one blob; one is revoked then purged, later both are purged. Require no leak after revocation, no premature shared deletion and honest “evidence purged” for old citations. Offline backups need a separate expiry policy.

- **7.5 — Crash recovery and idempotent jobs.** **Primary/current:** version states/content hashes/rebuild swap in part 18; **Secondary:** completeness of recovery is unverified. **Cheapest experiment:** Kill synthetic ingestion after blob write, evidence insert, vector write and just before/after index swap. Restart/reconcile; require no duplicate READY versions, inaccessible citations or READY records missing searchable evidence. Include disk-full and permission errors.

**Decision:** prioritise reliable single-PC ownership, restore and purge over distributed storage or a new database. Do not put the live SQLite WAL library on a network filesystem or treat a file-sync service as backup. A backup succeeds only after a restore drill proves its complete reference graph.

## 8. Beyond question answering

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
erDiagram
    direction TB
    SCOPE ||--o{ CONVERSATION : bounds
    CONVERSATION ||--o{ ANSWER : saves
    ANSWER ||--o{ CLAIM : states
    ANSWER ||--o{ OUTPUT_FIELD : extracts
    ANSWER ||--o{ DERIVED_VIEW : presents
    EVIDENCE_VERSION ||--o{ EVIDENCE_UNIT : contains
    CLAIM }o--o{ EVIDENCE_UNIT : cites
    OUTPUT_FIELD }o--o{ EVIDENCE_UNIT : cites
    DERIVED_VIEW }o--o{ EVIDENCE_UNIT : references
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827,rx:8px,ry:8px
    classDef key fill:#ECFDF5,stroke:#16A34A,color:#111827,rx:8px,ry:8px
    class SCOPE,CONVERSATION,ANSWER,CLAIM,DERIVED_VIEW card
    class OUTPUT_FIELD,EVIDENCE_VERSION,EVIDENCE_UNIT key
```

Proposed stored relationships: summaries, digests and extracted fields reference original evidence rather than becoming evidence themselves.

**Today — Current:** cited answers and short-term follow-up history exist. The classic session stores turns in memory; command-input history is not a durable, versioned conversation archive. Dedicated summaries, extraction jobs, digests and saved-conversation records are not part of the current architecture.

| Option | Fit for Docket | Verdict |
| --- | --- | --- |
| 8.1 Cited document/folder summaries | A summary cannot claim complete coverage from top-k hits. Enumerate a bounded document set/sections, state omitted or failed documents, and cite each finding. Reuse existing context limits rather than reopening part 19's whole-folder design. | **Trial** one-document summary first. |
| 8.2 Structured extraction to tables | JSON validity does not prove facts. Require each non-null field/cell to carry evidence ID, location and source version; missing data stays null, conflicts become explicit alternatives. Schema and row count must be bounded. | **Trial** a fixed two- or three-field schema. |
| 8.3 Digests of library changes | Start with deterministic added/changed/removed/failed counts, then optional cited change summaries. No background model daemon or email delivery; refresh only while open. Version differences need old and new evidence, not just current passages. | **Adopt** deterministic “since last visit” digest; **Watch** semantic scheduled digests. |
| 8.4 Saved conversations and exports | Save on request with scope, answer status, configuration and immutable evidence references. Recheck access on reopening, including previously rendered answer text. Purged evidence must be marked unavailable; follow-up text cannot silently become new evidence. | **Trial** saved final answers before full conversation browsing. |

**Evidence and cheapest experiments**

- **8.1 — Cited document/folder summaries.** **Primary capability:** existing scoped query/evidence pipeline; **Secondary:** useful coverage with today's retrieval is unmeasured. **Cheapest experiment:** Ten synthetic documents with known key points and one critical low-frequency fact each. Score factual support and key-point coverage separately; require zero unsupported claims and visible incomplete coverage.

- **8.2 — Structured extraction to tables.** **Primary:** [Ollama structured outputs](https://docs.ollama.com/capabilities/structured-outputs) constrains output to JSON/schema. **Cheapest experiment:** Extract dates/parties/amounts from ten public/synthetic documents. Require all populated cells to resolve to supporting evidence, correct nulls/conflicts and safe CSV export. Compare time/accuracy against repeated Q&A.

- **8.3 — Digests of library changes.** **Primary/current:** hashes, versions and refresh provide change inputs; **Secondary:** semantic-digest quality is unmeasured. **Cheapest experiment:** Edit/add/delete five fixture documents. Require every change once, explicit missing-source state and no claim of unseen changes while closed.

- **8.4 — Saved conversations and exports.** **Primary/current:** versioned evidence/retention from part 18; **Secondary:** storage/UI cost is unmeasured. **Cheapest experiment:** Save a synthetic conversation, edit/revoke/purge its source, restart and export. Require version-correct citations, no answer-content leakage after revocation, no provisional draft export and an accurate unavailable-evidence marker.

**Decision:** extraction and summaries are alternative views over the same evidence contract, not permission to relax it. No generated summary, corrected answer or saved conversation enters the evidence index automatically. This avoids recursively citing model output as if it were an original document.

## 9. Adapting small models to the user's documents

```mermaid
%%{init: {'theme':'base','flowchart':{'curve':'basis','nodeSpacing':40,'rankSpacing':46},'themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
flowchart TB
    A("Reviewed private relevance pairs") --> B("Freeze held-out document families")
    B --> C("Is the positive evidence in the candidate pool?")
    C -->|yes| D("Optional small reranker training trial")
    C -->|no| E("Diagnose parsing and retrieval first")
    E -.->|persistent domain misses| F("Optional embedder training trial")
    D --> G("Check recall, latency, memory and deletion lineage")
    F --> G
    G -->|passes| H("Retain a versioned private model artifact")
    G -.->|fails| E
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    classDef off fill:#F3F4F6,stroke:#E5E7EB,stroke-dasharray:4 3,color:#111827;
    class A,B,C,E card;
    class G,H key;
    class D,F off;
```

Conditional adaptation path: reviewed labels and a permitted training runtime are prerequisites, and tuning must beat the frozen generic baseline.

**Today — Current:** the embedder is generic; reranking is an optional experiment, not the default; no per-user training pipeline is described. Part 19 already owns choosing generic embedders/rerankers. This section concerns adaptation only.

| Option | Fit for Docket | Verdict |
| --- | --- | --- |
| 9.1 Fine-tune an embedder on question–positive–hard-negative triples | Document text alone supplies no trustworthy relevance labels. Conflicting years/units make mined negatives easy to mislabel. Updating the embedder changes the vector space and requires a separate index/full re-embed. | **Watch** until reviewed labels and a permitted local training runtime exist. |
| 9.2 Fine-tune a small cross-encoder reranker | Avoids re-embedding the corpus, but cannot retrieve evidence absent from the candidate pool. Another model/runtime and recurring query latency are costs. It may fit the PC; actual training memory and serving via Ollama are unverified. | **Watch**, preferable to embedder tuning only if a stable candidate pool contains the missing positives. |
| 9.3 Per-user adapters/LoRA, synthetic labels and continual learning | Small data can overfit phrasing, entrench corrections and expose sensitive text in model weights. Purging a document does not remove its influence from a trained model. Users need artifact lineage and retrain/delete controls. | **Skip** automatic online learning; **Watch** offline adapters. |

**Evidence and cheapest experiments**

- **9.1 — Fine-tune an embedder on question–positive–hard-negative triples.** **Primary:** [Sentence Transformers training](https://www.sbert.net/docs/sentence_transformer/training_overview.html) and [hard-negative mining](https://www.sbert.net/docs/package_reference/util/hard_negatives.html). Additional fit constraints: Training is outside Ollama and ROCm training compatibility is separate from inference support. **Cheapest experiment:** First collect a few hundred reviewed triples and a held-out document-family split. This count is a trial budget, not a proven minimum. Train one small candidate offline later; require ≥5 points all-spans recall improvement outside noise, no original-set loss, and report wall time/peak memory/full re-index cost.

- **9.2 — Fine-tune a small cross-encoder reranker.** **Primary:** [cross-encoder training overview](https://sbert.net/docs/cross_encoder/training_overview.html) supports relevance training. **Cheapest experiment:** Label 200–500 candidate pairs with hard year/unit negatives, grouped held-out by source family. Compare frozen generic versus tuned model. Require ≥5 points final all-spans recall, no regression and latency within E4's added-time budget; serveability must be proved before product work.

- **9.3 — Per-user adapters/LoRA, synthetic labels and continual learning.** **Primary:** training docs support custom datasets; **Secondary:** reliable benefit and AMD/toolchain fit here are not established. **Cheapest experiment:** Before any training, simulate deletion through the dataset/model lineage and compare reviewed versus synthetic labels on held-out relevance pairs. If provenance and deletion cannot be explained, stop.

**Decision:** collect good relevance judgments first. Prefer no-training improvements already owned by part 19 until persistent, domain-specific misses remain with correctly parsed evidence. Inference fit on a 16 GB AMD card does not prove training fit. Labels, training inputs and model artifacts remain private, outside git; do not upload them to a tuning service.

## 10. Languages, including Indic scripts

```mermaid
%%{init: {'theme':'base','flowchart':{'curve':'basis','nodeSpacing':40,'rankSpacing':46},'themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
flowchart TB
    A("Native-script document") --> B("Decode and preserve original text")
    B --> C("Is usable text available?")
    C -->|yes| E("Store original-script evidence and locators")
    C -.->|no| D("Optional permitted OCR with provenance")
    D --> E
    E --> F("Build a separate normalised search view")
    F --> G("Retrieve with native and cross-language queries")
    G --> H("Bilingual review of claims, names and numbers")
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    classDef off fill:#F3F4F6,stroke:#E5E7EB,stroke-dasharray:4 3,color:#111827;
    class A,B,C,F,G card;
    class E,H key;
    class D off;
```

Proposed language checks: preserve original script for citations and evaluate OCR, retrieval and answer support separately.

**Today — Current:** there is no language-stratified accuracy/OCR evaluation in the documented gold sets. The current embedder's [official Qwen3 model card](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B) advertises 100+ languages and cross-lingual/code retrieval (**Primary**); that is a reason to test the existing model first, not a Docket Hindi/Bengali quality claim. Unicode text extraction, OCR, search tokenisation and answer generation must each succeed.

| Option | Fit for Docket | Verdict |
| --- | --- | --- |
| 10.1 Existing embeddings with native-script queries/evidence | No new model or re-index recipe if existing outputs are adequate. English-question/Indic-document retrieval must be tested separately from same-language retrieval. Full-text matching may behave differently by script. | **Trial** current stack first. |
| 10.2 Indic OCR packs: Tesseract versus PP-OCRv5 | Start with CPU OCR; pack availability is not accuracy. Paddle introduces another framework, and native AMD execution is unverified. Under strict Ollama-only model serving, external OCR models also need an explicit auxiliary-tool decision. | **Trial** already-available local OCR; **Watch** new OCR runtimes until permitted and benchmarked. |
| 10.3 Search-only Unicode normalisation and optional transliteration | Preserve evidence text verbatim. Maintain a separate normalised search representation with reversible offsets. Do not strip combining marks or normalise away meaningful digits/units; transliterated text is not a primary citation. | **Adopt** explicit normalisation policy; **Trial** transliteration only on observed misses. |
| 10.4 Translate queries or evidence locally | Translating entire libraries increases ingest/storage costs and risks changing numbers, names and qualifiers. Translation is a derivative search aid, not the citable original. It adds a non-Ollama model runtime unless a supported alternative is chosen. | **Watch** full-document translation; **Trial** bounded query translation only if native/cross-lingual retrieval fails and runtime policy permits. |
| 10.5 Indic speech and code-switching | Current card guidance has moved beyond the older candidate. Neither supports an assumed Ollama deployment or proven RX 9070 XT performance. Code-switching, accents, speaker names and numeric accuracy need local labels. | **Watch**, following §2's audio/runtime gate. |

**Evidence and cheapest experiments**

- **10.1 — Existing embeddings with native-script queries/evidence.** **Primary:** Qwen3 embedding card. **Cheapest experiment:** Freeze 10 facts each in English, Hindi and Bengali, born-digital plus scans, with bilingual human-checked questions. Measure extracted-text accuracy, any/all-span recall, exact names/numbers and claim support by language. Add Tamil/another actual user language next, not every advertised language at once.

- **10.2 — Indic OCR packs: Tesseract versus PP-OCRv5.** **Primary:** [Tesseract language files](https://tesseract-ocr.github.io/tessdoc/Data-Files-in-different-versions.html); [PP-OCRv5 multilingual docs](https://www.paddleocr.ai/v3.3.0/en/version3.x/algorithm/PP-OCRv5/PP-OCRv5_multi_languages.html) list supported scripts/languages; [2025 technical report](https://arxiv.org/abs/2507.05595) describes the OCR stack. **Cheapest experiment:** Twenty manually transcribed crops across Devanagari/Bengali and a user-relevant southern script. Report character error, exact amount/date/name errors and bounding-box citation quality; compare clean/noisy scans and CPU latency. No blanket language-support claim from a pack list.

- **10.3 — Search-only Unicode normalisation and optional transliteration.** **Primary:** [Unicode UAX #15](https://www.unicode.org/reports/tr15/) defines normalisation; **Secondary:** transliteration benefits for this corpus are unmeasured. **Cheapest experiment:** Equivalent composed/decomposed forms, mixed Latin/Indic numerals and names with spelling variants. Require stable original quotes/locators and measure additional retrieval hits and false matches.

- **10.4 — Translate queries or evidence locally.** **Primary:** [IndicTrans2](https://github.com/AI4Bharat/IndicTrans2) supports 22 scheduled Indic languages. **Cheapest experiment:** Twenty cross-language questions. Compare original-only versus original plus translated query on recall; bilingual review must confirm unchanged meaning. Require a gain without increased false hits and citations exclusively to original evidence.

- **10.5 — Indic speech and code-switching.** **Primary:** [IndicConformer card](https://huggingface.co/ai4bharat/indic-conformer-600m-multilingual) covers 22 languages and now points to [Indic-Transcribe](https://huggingface.co/bodhan-ai/indic-transcribe-core), which advertises 25. **Cheapest experiment:** Later compare a multilingual Whisper model and the current Indic candidate on a public 5-minute Hindi/English sample. Report WER plus entity/number error and real-time factor, including CPU fallback. Vendor quality claims do not decide the result.

**Decision:** measure the present multilingual stack before buying complexity. Keep original script in evidence/citations, store OCR/translation provenance, and use human reviewers who can read the evaluated language. Do not substitute an English-only semantic judge for bilingual support checking or call a transliteration benchmark native-script accuracy.

## How this fits with part 19

[Part 19 §13](19-advanced-alternatives-research.md#13-order-of-work) owns the answer-quality waves. This document supplies responsiveness, evidence intake, operations and private evaluation around them. “Parallel” means independent work can proceed in the same period; it does not mean running competing model experiments concurrently on this GPU.

| Part 19 wave | This document's items |
| --- | --- |
| Wave 1 — model bake-off, wider pool, simulated whole-folder read | **Parallel:** §1 timing/progress, §4 feedback design, §7 locking/restore. **Depends:** model-specific residency, quantisation and helper comparisons use the bake-off winner. **Overlap:** context-size timing is recorded once in the Wave 1 runs. |
| Wave 2 — escalation, small reranker, prompt optimisation | **Parallel:** §2 text intake and §5 reproducible setup. **Depends:** §1 prefix-cache trials follow a stable escalation/prompt recipe. **Overlap:** §9 training is deferred until the generic reranker baseline exists; no duplicate model bake-off. |
| Wave 3 — sentence verifier, spreadsheet query, claim labels | **Parallel:** §4 real-slice collection and §7 purge/retention. **Depends:** §6 query containment precedes executable queries; §8 structured outputs use accepted evidence. **Overlap:** share claim labels, phase timing and support evaluation, not a second verifier study. |
| Wave 4 — generated passage context, vision parser on scans | **Parallel:** §3 browser/export adapters when demanded. **Depends:** §2 screenshot/legacy intake and §10 OCR/language trials reuse proven provenance. **Overlap:** one scan/OCR fixture slice; §10 adds script accuracy rather than repeating the parser comparison. |

Current Ollama-serving and local-only constraints apply to both documents. Model sizes/storage are now inspected (§1), but part 19's unverified model/benchmark claims remain **Secondary** until separately checked; this update does not promote them to primary evidence.

## 11. Ranked roadmap across areas

```mermaid
%%{init: {'theme': 'base', 'themeVariables': {'primaryColor': '#F3F4F6', 'primaryBorderColor': '#E5E7EB', 'primaryTextColor': '#111827', 'lineColor': '#6B7280', 'fontFamily': 'ui-sans-serif, system-ui, sans-serif', 'quadrant1Fill': '#F3F4F6', 'quadrant2Fill': '#ECFDF5', 'quadrant3Fill': '#F3F4F6', 'quadrant4Fill': '#F3F4F6', 'quadrant1TextFill': '#111827', 'quadrant2TextFill': '#111827', 'quadrant3TextFill': '#111827', 'quadrant4TextFill': '#111827', 'quadrantPointFill': '#16A34A', 'quadrantPointTextFill': '#111827', 'quadrantXAxisTextFill': '#111827', 'quadrantYAxisTextFill': '#111827', 'quadrantTitleFill': '#111827', 'quadrantInternalBorderStrokeFill': '#6B7280', 'quadrantExternalBorderStrokeFill': '#E5E7EB'}}}%%
quadrantChart
    title Expected impact versus effort
    x-axis Lower effort --> Higher effort
    y-axis Lower impact --> Higher impact
    quadrant-1 Stage carefully
    quadrant-2 Start early
    quadrant-3 Demand first
    quadrant-4 Defer
    Progress and timing:::early: [0.18, 0.88]
    Locking and restore:::early: [0.43, 0.80]
    Private feedback:::early: [0.25, 0.67]
    Text intake:::early: [0.39, 0.57]
    Runtime trials:::later: [0.65, 0.72]
    Local MCP:::later: [0.56, 0.41]
    Desktop shell:::later: [0.78, 0.49]
    ASR and tuning:::later: [0.87, 0.21]
    classDef early color:#ECFDF5,stroke-color:#16A34A,stroke-width:2px
    classDef later color:#F3F4F6,stroke-color:#E5E7EB,stroke-width:1px
```

Qualitative roadmap groups, not measurements: green highlights early work, while high-effort items remain conditional on their listed gates.

Order combines expected user benefit, evidence strength and prerequisites; it is not a return-on-investment measurement. Effort estimates are **Secondary**, for one developer including focused validation: **S** ≈1–3 days, **M** ≈4–10 days, **L** ≈2–4 weeks. Driver/installer/platform work may exceed these estimates. Expected impacts are qualitative hypotheses; no new speed/accuracy percentage is promised.

Part 19's already-ranked search/answer-quality experiments remain a parallel prerequisite for accuracy. This roadmap does not put new formats or UI work ahead of fixing known search failures by relabelling that work as future research.

| Rank | Action and areas | Effort | Expected impact |
| --- | --- | --- | --- |
| 1 | Measure latency phases, add immediate progress and trial finite model residency (1) | S–M | High responsiveness; establishes where time is spent |
| 2 | Cross-process writer/maintenance lock and shared model admission (7,3) | M | High integrity; enables multiple windows/integrations |
| 3 | Offline/network audit, injection suite, sensitive-log/export policy (6) | M | High privacy/trust protection |
| 4 | Opt-in feedback → reviewed private gold candidates; design the real slice (4) | M | High decision quality; exposes actual failure mix |
| 5 | Text/Markdown/CSV and static HTML with exact locators (2) | M | High content coverage at low compute cost |
| 6 | Coordinated backup/restore, then purge/retention interface (7) | M | High recovery/storage control |
| 7 | One reproducible Ubuntu wheel route and guided first-run preflight (5) | M | High setup reliability |
| 8 | Trial provisional streaming and cancellation (1) | M | High perceived responsiveness, not assured total speed |
| 9 | Trial Ollama ROCm/Vulkan, Flash Attention/Q8 KV, adjacent weight precision (1) | M | Potential medium/high latency or memory gain |
| 10 | Read-only stdio MCP and a local editor CLI workflow (3) | M | Medium workflow reach |
| 11 | Small helper rewrite trial and multilingual baseline (1,10) | M | Potential medium latency/language benefit |
| 12 | Fixed-schema extraction, one-document summary, saved accepted answers (8) | M–L | Medium reuse of existing evidence |
| 13 | MIME email, then MSG/legacy Office/screenshots (2,6) | L | Medium/high for users with these corpora |
| 14 | Large-library stress and crash-recovery drills; ANN only if needed (7) | M–L | High only when real workload grows |
| 15 | Thin desktop/setup usability trial; one Linux artifact, then native OS smoke tests (5) | L | Conditional setup/accessibility gain |
| 16 | Conditional auxiliary ASR/Indic OCR/translation workers (2,10) | L | High for specific unmet content needs |
| 17 | Dedicated HTTP/browser clients, semantic digests (3,8) | M–L | Conditional convenience |
| 18 | Alternative serving, speculative decoding and domain fine-tuning (1,9) | L | Highly uncertain |

**Sequencing and promotion gates**

| Rank | Order relative to part 19 | Promotion evidence |
| --- | --- | --- |
| 1 | Parallel with Wave 1. Measure baseline timings before choosing a winner. | Synthetic traces plus cold/warm target-PC timings; no quality change assumed |
| 2 | Parallel with Wave 1; prerequisite for §3 multi-client adapters. | Two-process conflict/kill drill before adding new clients |
| 3 | Parallel with Waves 1–2; sandbox boundary must precede Wave 3 executable queries. | Existing G4 plus canaries; no unauthorised actions/network, reported answer-contamination rate |
| 4 | Parallel with Wave 1; approved labels feed Waves 2–3 evaluation. | Consent, private copies, frozen family splits and part 08 calibration; collection is not a milestone pass |
| 5 | Parallel with Wave 2; freeze new-format fixtures before release comparisons. | Round-trip fixtures and original ingestion/retrieval gate |
| 6 | Parallel with Wave 1 operational work; before migration/update deployment. | Restore drill, shared-blob and revoked-citation checks |
| 7 | After Wave 1 model bake-off, pin chosen model/configuration; packaging work can start in parallel. | Clean-VM install/offline operation; no silent dependency/model updates |
| 8 | After Wave 1 model bake-off; preserve Wave 3 acceptance/verification status as it develops. | Only authoritative final output saved/exported; repair/revoke/disconnect checks |
| 9 | After Wave 1 model bake-off; repeat when Wave 2 prompt/context recipe stabilises. | Pinned same-model paired runs, actual GPU offload and full quality gate |
| 10 | After locking/security and a stable Wave 2 service contract; fully local clients only. | Locks/policy first; fully local client verified; exact evidence resolution |
| 11 | After Wave 1 model bake-off for helpers; language baseline can run in parallel with Wave 2. | Held-out follow-ups/routes, no model thrashing; language-specific retrieval/support results |
| 12 | After Wave 2 coverage design; share Wave 3 claim-support gates. Save only accepted answers. | Per-field/claim support and explicit coverage; retention/access checks |
| 13 | Alongside Wave 4 parser trials; reuse their scan fixtures and provenance controls. | Adapter provenance, bounded sandboxed parsing and format-specific evidence opening |
| 14 | Parallel with Waves 2–4 as workload grows; do not replace Wave 1 recall evaluation with throughput. | Stage-failure convergence, bounded memory, measured scoped-search latency/recall |
| 15 | After stable Waves 2–3 services and measured setup friction; platform smoke tests remain separate. | Observed first-run blockers, service reuse, native test matrix |
| 16 | After a runtime-policy decision; share Wave 4 OCR fixtures and §10 bilingual review. | Explicit runtime-policy decision, bilingual labels, timestamps/crops and measured AMD/CPU fit |
| 17 | After stable Wave 2 service/intake contracts and §3 access controls; semantic digests share Wave 3 support checks. | Concrete demand, auth/origin checks, snapshot/coverage semantics |
| 18 | After Waves 1–2 generic baselines; §9 tuning also needs §4 labels and deletion lineage. | Bottleneck evidence, runtime-policy change, reviewed labels and deletion lineage |

**Stop rules:** no helper deployment that evicts the main model and worsens p90; no runtime default chosen from raw tokens/s alone; no format called supported without resolvable stored evidence; no new hosted inference/connector dependency; no automatic training on corrections; no desktop rewrite without demonstrated user friction. A trial that ties goes to the simpler system.

### Combined top 10 across parts 19 and 20

Proposed ordering, with **Secondary** impact judgments; the cited Docket failure measurements motivate the first accuracy experiments. Independent operational work can proceed alongside the waves.

1. **Part 20 §1 — phase timing and immediate progress, alongside Wave 1:** identify real delays and make waiting understandable before adding model calls.
2. **Part 19 Wave 1 — answer-model bake-off:** use installed candidates to choose the model every later prompt/runtime experiment depends on.
3. **Part 19 Wave 1 — confirm the wider pool with the selected model:** targets the measured dominant search-miss failure category without another model call.
4. **Part 19 Wave 1 — simulate whole-folder reads, then Wave 2 escalation if it wins:** tests retrieval-miss recovery cheaply before building orchestration.
5. **Part 20 §§6–7 — process ownership, offline/injection checks and restore:** protects evidence integrity before more clients, migrations or executable query experiments.
6. **Part 20 §4 — reviewed feedback and the private real-document slice, alongside Waves 1–3:** supplies representative, consented evidence for later decisions without training automatically.
7. **Part 19 Wave 2 — small reranker and prompt optimisation trials:** establish generic quality baselines before domain fine-tuning or cache-specific infrastructure.
8. **Part 19 Wave 3 — claim labels and sentence-verifier trial:** checks support beyond valid citation IDs, sharing part 20's private evaluation and timing boundaries.
9. **Part 20 §1 — residency, provisional streaming and pinned AMD runtime trials, after Wave 1:** improve responsiveness on the chosen model without guessing from storage size or raw tokens/s.
10. **Part 20 §§2,5 — text/Markdown/CSV/HTML evidence intake and reproducible Ubuntu setup, alongside Wave 2:** expands practical coverage with low compute cost and makes the tested configuration repeatable.

Part 19 Wave 3's spreadsheet-query trial remains gated by §6 containment and its own numeric experiment; it is not cancelled by being outside this top ten. Wave 4 parser work, languages, auxiliary transcription and domain tuning remain workload-driven.

## 12. What could not be verified

1. **Remaining runtime/hardware unknowns:** exact ROCm/AMD driver versions, Ollama backend/build details beyond reported 0.32.15, actual GPU offload under inference, peak VRAM/RAM and model coexistence, full model digests/quantisations, and Torch HIP build/runtime compatibility.
2. **Speed:** overall p50/p90 values are now summarised from saved runs (§1), but no target-PC ROCm/Vulkan/llama.cpp comparison, residency/coexistence measurement, prefill/decode breakdown, cache hit rate, draft acceptance, stream timing or quantisation quality result was obtained. All expected Docket speed gains remain **Secondary** hypotheses.
3. **Serving parity:** durable/per-session Ollama KV-cache guarantees, speculative-decoding availability in the installed Ollama, equivalent templates/embedding behavior in llama.cpp and AMD Flash Attention/KV support for the selected builds remain unverified. Check actual release help/API behavior before choosing flags.
4. **Packaging/platforms:** clean wheel/AppImage/Flatpak installation, native library availability, Windows GPU support for this exact card/build, macOS performance, signing/notarisation cost and desktop feature completeness were not tested. The desktop package's existence is not a shipping-readiness finding.
5. **New formats:** upstream Docling's current list was verified, but format behavior of the inspected Docling 2.129.0 installation, new adapter fidelity, attachment/conversion lineage and offline behavior were not. MSG/legacy Office edge-case coverage remains open.
6. **Audio and languages:** no local ASR/OCR/translation runtime was run, no AMD training/auxiliary inference compatibility was established, and no Hindi/Bengali/other-language gold set was evaluated. Language counts and author benchmark claims do not establish usable Docket quality. Indic-Transcribe's practical fit and code-switch accuracy remain open.
7. **Editor integration:** the official VS Code MCP page timed out. Its current feature/security details are **Secondary** leads, not confirmed claims. Browser native messaging was confirmed from Chrome documentation, but a Docket bridge and Firefox/Safari parity were not tested.
8. **Privacy/security:** no packet capture, dependency telemetry audit, prompt-injection run, sandbox escape assessment, encryption coverage check or secret-detector evaluation was performed. No “injection-proof,” “zero telemetry verified” or secure-erasure claim is justified.
9. **Robustness:** large-library ceilings, cross-store crash windows, purge/sweep completeness, backup consistency and restore time were not exercised. The design must validate them on fixtures before claiming guarantees.
10. **Learning/product value:** there is no representative real-document slice or controlled measurement of feedback quality, fine-tuning benefit, summary/extraction usefulness or the value of reviving the desktop shell. Proposed sample sizes, thresholds, effort and impact are explicitly judgments, not results.

Only this research file was updated. Inspection was read-only; no other files were created or changed, and no implementation or data migration was performed.
