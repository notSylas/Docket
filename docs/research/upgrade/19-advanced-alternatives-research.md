# Advanced Alternatives: Research Findings

Status: **Research, not decided.** Written 2026-10-11 against the architecture in [18-current-architecture.md](18-current-architecture.md). It surveys newer techniques and models for each part of Docket, judges each against this project's constraints (one PC, 16 GB GPU, local-only, cited answers, small folders), and ranks what to try. Nothing here is built. Every candidate must pass the experiment protocol in [part 08](08-evaluation-and-benchmarks.md) before it changes a default.

How the evidence is labelled:

- **Measured here**: a number from Docket's own gold sets.
- **Primary**: a paper or the vendor's own documentation.
- **Secondary**: a blog, guide or search summary. Treat these as leads to verify, not facts. Several model and benchmark claims below are secondary and the sources disagree with each other.

## 1. The short answer

Three findings matter more than the rest:

1. **The biggest wins are cheap and config-level.** A different answer model already installed on this machine, a wider candidate pool, and "send the whole folder when it is small" need no new architecture. Measured here, retrieval misses are about 70% of failures, and once retrieval improves, answer errors become the next ceiling.
2. **The right shape is "retrieve, check, escalate".** The literature's best-supported design is not CAG or RAG but a hybrid: answer from retrieval first, and escalate to a long-context read only when retrieval looks insufficient. Docket already has every piece needed to try it.
3. **Trust is the largest unbuilt capability, and small local verifiers now exist for it.** Purpose-built grounding checkers (hundreds of millions of parameters, not billions) can check each sentence against its cited passage. That is what part 07 needs and it fits beside the answer model on this GPU.

Things that sound advanced but do not fit this project now: knowledge-graph RAG, a free-roaming agent, and replacing the vector store.

## 2. Where each alternative plugs in

```mermaid
%%{init: {'theme':'base','flowchart':{'curve':'basis','nodeSpacing':36,'rankSpacing':44},'themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
flowchart TB
    A["<b>Reading documents</b><br/>today: one parser for PDF and Word<br/>alternative: a vision parser for scans and hard tables"]
    B["<b>Making passages</b><br/>today: fixed windows with file and sheet context<br/>alternative: model-written context, late chunking"]
    C["<b>Search</b><br/>today: full-text + vectors, 8 passages<br/>alternative: wider pool, reranker, better embeddings"]
    D["<b>Deciding how to answer</b><br/>today: one fixed path<br/>alternative: retrieve, check, escalate to whole folder"]
    E["<b>Numbers and tables</b><br/>today: the model does arithmetic<br/>alternative: run a small query over the sheet"]
    F["<b>Writing the answer</b><br/>today: one 14B model, hand-written prompts<br/>alternative: model bake-off, optimised prompts"]
    G["<b>Checking the answer</b><br/>today: citation labels only<br/>alternative: a small verifier per sentence"]
    A --> B --> C --> D --> E --> F --> G
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    class A,B,E card;
    class C,D,F,G key;
```

Green cards are where the evidence and Docket's own measurements agree that change pays off first.

## 3. Ranking at a glance

| # | Alternative | Replaces or adds | Verdict | Why | Evidence |
| --- | --- | --- | --- | --- | --- |
| 1 | Answer-model bake-off | The 14B answer model | **Try first** | Config only; candidates already installed; answer errors are the next ceiling | Measured here + secondary |
| 2 | Wider pool, more passages sent | 8 of 8 passages | **Adopt after bake-off** | Recall +11 points on the hard set, no model call | Measured here |
| 3 | Retrieve, check, escalate (whole-folder read for small folders) | Single fixed path | **Try first** | Best-supported hybrid in the literature; removes retrieval as a failure mode for small folders | Primary |
| 4 | Sentence-level grounding verifier | Label-only citation check | **Trial** | Small local models exist; it is the missing trust layer | Primary, modest accuracy |
| 5 | Run a query for spreadsheet questions | Model arithmetic | **Trial** | Code execution helps numeric questions; the current planner was neutral | Primary + measured here |
| 6 | Reranker | Rank fusion alone | **Trial, flag only** | Helped the hard set (+9), not the general set | Measured here |
| 7 | Model-written passage context | Deterministic context line | **Trial** | Large reported retrieval gains; costs one model pass over the library | Primary (vendor) |
| 8 | Automatic prompt optimisation | Hand-written prompts | **Trial** | Reported gains on 8B-class open models; uses the gold sets directly | Primary |
| 9 | Vision parser for scans and complex tables | One parser for all PDFs | **Watch, trial on scans** | Newer small models lead parsing benchmarks; born-digital files gain little | Secondary |
| 10 | Bigger or different embedding model | 0.6B embedder | **Watch** | Gains are modest and require a full re-embed | Secondary |
| 11 | Persistent model cache between questions | Re-reading the context each time | **Watch** | Useful only if whole-folder reads are adopted | Secondary |
| 12 | Page-image retrieval | Text-only search | **Watch** | Strong on visually rich pages; heavy storage; unproven on a small GPU | Primary + secondary |
| 13 | Knowledge-graph retrieval | Passage retrieval | **Skip for now** | High indexing cost, mixed accuracy, no clear win on small corpora | Primary |
| 14 | Free agent loop | Fixed pipeline | **Skip** | Measured 47% against 82% here | Measured here |

```mermaid
%%{init: {'theme':'base','themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','quadrant1Fill':'#F3F4F6','quadrant2Fill':'#ECFDF5','quadrant3Fill':'#FFFFFF','quadrant4Fill':'#F9FAFB','quadrant1TextFill':'#6B7280','quadrant2TextFill':'#16A34A','quadrant3TextFill':'#6B7280','quadrant4TextFill':'#6B7280','quadrantPointFill':'#16A34A','quadrantPointTextFill':'#111827','quadrantXAxisTextFill':'#6B7280','quadrantYAxisTextFill':'#6B7280','quadrantTitleFill':'#111827','quadrantInternalBorderStrokeFill':'#E5E7EB','quadrantExternalBorderStrokeFill':'#E5E7EB','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
quadrantChart
    title Expected impact against effort
    x-axis Low effort --> High effort
    y-axis Low impact --> High impact
    quadrant-1 Plan carefully
    quadrant-2 Do first
    quadrant-3 Skip for now
    quadrant-4 Avoid
    Model bake-off: [0.12, 0.74]
    Wider pool: [0.08, 0.62]
    Escalate to whole folder: [0.32, 0.82]
    Grounding verifier: [0.58, 0.84]
    Query for spreadsheets: [0.62, 0.68]
    Reranker: [0.3, 0.42]
    Written passage context: [0.45, 0.55]
    Prompt optimisation: [0.4, 0.6]
    Vision parser: [0.7, 0.4]
    Bigger embedder: [0.5, 0.25]
    Graph retrieval: [0.88, 0.2]
    Free agent: [0.75, 0.08]
```

The positions are judgments from the evidence below, not measurements. The experiments in section 15 replace them with numbers.

## 4. Answer model

**Today.** One 14B model writes every answer, with sampling on and thinking on. Measured here, when retrieval improved on the hard set, answer errors rose from 11 to 20, so the model is the next limit.

**What is newer.** Guides for 16 GB cards in 2026 most often name an open-weight 20B reasoning model (about 12 GB of weights, with function calling and structured output), a newer 12B model from the Gemma family, a 24B Mistral model that is tight on 16 GB, and newer Qwen releases that mostly need more than 16 GB. These are **secondary** sources and they disagree on sizes and rankings.

**On grounded answers specifically**, the one widely cited faithfulness leaderboard puts the current 14B model in the low single digits for hallucinated summaries, and the 20B alternative in a similar range on a different snapshot, so there is **no clear faithfulness winner** in what I found. General-intelligence indexes favour the 20B model slightly, but those are not grounded-answer tests.

**Fit.** Several candidates are already downloaded on this machine (a 30B model from the same family, a 12B Gemma, a 14B Phi, a 14B reasoning model), so a bake-off costs only GPU time.

**Recommendation.** Run the bake-off before anything else, because every later experiment depends on which model is in the seat. Judge on Docket's own sets, not on public leaderboards.

Sources: [16 GB guide](https://localllm.in/blog/best-local-llms-16gb-vram), [open-weight overview](https://huggingface.co/blog/daya-shankar/open-source-llm-models-to-run-locally), [faithfulness benchmark paper](https://arxiv.org/pdf/2505.04847), [hallucination leaderboard](https://github.com/vectara/hallucination-leaderboard/tree/hhem-2.3-old-dataset), [model comparison](https://artificialanalysis.ai/models/comparisons/gpt-oss-20b-vs-qwen3-14b-instruct-reasoning).

## 5. Retrieve, check, escalate

**Today.** Every question takes the same path: search, take the top passages, answer. If the right rows are not in the top passages, the answer is wrong or abstains.

**The alternatives.**

- **Cache-augmented generation (CAG)** loads the whole knowledge base into the model once and answers with no search step. Its authors say it suits a limited, manageable knowledge base, because everything must fit in the context window. **Primary.**
- **Long context versus retrieval.** A study across nine datasets found long-context reading beats retrieval on average, while retrieval costs far less. Its hybrid, **Self-Route**, asks the model whether the retrieved passages are enough and falls back to the long read only when they are not, keeping most of the accuracy at a fraction of the cost. **Primary**, with the exact percentages from secondary summaries.
- **Corrective retrieval** adds a light evaluator that scores retrieved passages and triggers a rewrite-and-retry when they look weak. Reported gains come from 7B-class models. **Primary**, figures secondary.

```mermaid
%%{init: {'theme':'base','flowchart':{'curve':'basis','nodeSpacing':36,'rankSpacing':42},'themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
flowchart TB
    A["<b>Question in a folder</b>"]
    B["<b>Search and answer</b><br/>the fast path, as today"]
    C{"Supported and complete?"}
    D["<b>Done</b><br/>cited answer"]
    E{"Folder small enough to read whole?"}
    F["<b>Read the whole folder</b><br/>every passage in context, folder text first"]
    G["<b>Search again, wider</b><br/>rewrite, larger pool"]
    H["<b>Answer or abstain</b><br/>with what was tried"]
    A --> B --> C
    C -->|yes| D
    C -->|no, or abstained| E
    E -->|yes| F --> H
    E -->|no| G --> H
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    class A,B,C,E,G,H card;
    class D,F key;
```

**Fit.** Measured here, the real library is about 194,000 tokens, far beyond the 14B model's roughly 41,000-token window and this GPU's memory, so whole-library caching is out. But folder sizes range from under 1,000 to 176,000 tokens, and a typical project folder of a few documents (about 16,000 tokens) fits. The folder-first design means the unit of work is already a folder.

**Costs to measure.** The first question pays to read the folder (tens of seconds, unmeasured). Long contexts can lose detail in the middle with mid-size models. Memory grows with context length.

**Recommendation.** Try it. It is the single most promising structural change, and existing settings can simulate it before any code is written.

Sources: [CAG paper](https://arxiv.org/pdf/2412.15605), [long context or retrieval, with Self-Route](https://arxiv.org/pdf/2407.16833), [corrective retrieval](https://arxiv.org/pdf/2401.15884).

## 6. Search quality

**Today.** Full-text and vector search, fused, eight passages. Passages carry a deterministic context line (file, heading, sheet, fiscal year).

| Lever | What the evidence says | Fit for Docket |
| --- | --- | --- |
| Wider pool, more passages | **Measured here**: all-spans recall 58.7% to 69.6% on the hard set, strict accuracy 57.1% to 61.2% (direction consistent, not significant alone) | Adopt after the model bake-off |
| Reranker | **Measured here**: an 8B yes/no reranker gave +9 questions on the hard set and +1 on the general set. Newer small rerankers (0.6B) report better benchmark scores than the family tried so far; one leading model has a non-commercial licence to check. **Secondary** | Keep behind a flag; re-test with a purpose-built 0.6B reranker |
| Model-written passage context | A vendor study reports top-20 retrieval failures falling from 5.7% to 3.7% with contextual embeddings and to 2.9% with contextual full-text added. **Primary (vendor)** | One model pass over about 1,400 passages for this library; worth a trial against the existing deterministic line |
| Late chunking | Embed the whole document, then pool per passage, so each passage vector knows its neighbours. Gains grow with document length. **Primary** | Needs a long-context embedder run outside the current model server; a later trial |
| Larger or newer embedder | The current 0.6B embedder is rated near the frontier for its size; 4B and 8B siblings score higher but need a full re-embed and more memory. A 300M on-device model is smaller but has a 2,000-token limit. **Secondary** | Low priority; the current choice is sound |
| Lexical strength on small corpora | One adversarial benchmark shows plain lexical search beating a large dense embedder on a tiny keyword-heavy corpus. **Secondary, single source** | Supports keeping full-text search as an equal leg, which Docket already does |

Sources: [contextual retrieval](https://anthropic.com/news/contextual-retrieval), [late chunking](https://arxiv.org/html/2409.04701v1), [embedding paper](https://arxiv.org/pdf/2506.05176), [embedding comparison](https://www.morphllm.com/ollama-embedding-models), [reranker benchmark](https://arxiv.org/pdf/2606.19037), [reranker release notes](https://jina.ai/de/news/jina-reranker-v3-0-6b-listwise-reranker-for-sota-multilingual-retrieval/).

## 7. Numbers and spreadsheets

**Today.** The model reads spreadsheet rows as text and does the arithmetic itself. A planning stage that names cells and lets a calculator compute was built and **measured neutral**: the model produced a usable plan in about a third of runs.

**What is newer.** Table question-answering systems in 2025 converge on executing code or SQL for the mechanical part and leaving reasoning to the model: load the table, have the model write a short query, run it in a sandbox, and return the result with the rows it used. Hybrid designs route only numeric questions that way. A spreadsheet-compression method reports a 96% token reduction for encoding sheets, with question answering a weaker, separate result and no public release. **Primary** for the designs, no clean head-to-head against plain text.

**Fit.** Docket already stores workbooks and can read exact ranges. Writing one query against a whole sheet is a simpler task for a local model than naming individual cells, which is where the earlier attempt failed. The result also produces a derivation record, which part 07 needs to verify derived numbers.

**Recommendation.** Trial, after the model bake-off. Success means numeric accuracy on the hard set rises without wrongful refusals.

Sources: [hybrid SQL and text reasoning](https://aclanthology.org/2025.naacl-long.445.pdf), [table model with code execution](https://aclanthology.org/2025.findings-acl.538.pdf), [table QA shared-task system](https://arxiv.org/pdf/2506.09657), [spreadsheet encoding](https://arxiv.org/html/2407.09025v1).

## 8. Checking the answer

**Today.** A citation is accepted if its label exists. Nothing checks that the passage supports the sentence. This is the largest gap between the design (part 07) and the build.

**What is newer.**

- **Small grounding checkers.** A compact fact-checker built for exactly this task reports accuracy comparable to a much larger general model on an aggregate of ten grounding datasets. An encoder-based detector trained on a retrieval hallucination corpus works at the token level and is described as about thirty times smaller than the best general models. An open detector with no length limit is also available. **Primary.**
- **A caution.** An independent benchmark found these detectors only moderately accurate (balanced accuracy below 78%), with larger models generally better. They are a filter, not a guarantee. **Primary.**
- **Quote first, then write.** Selecting the supporting sentences first and generating only from them makes the selection itself the citation, and its authors report shorter, more precise citations and less human checking time. Constrained generation that interleaves a reference with each claim is a related approach. **Primary.**

```mermaid
%%{init: {'theme':'base','flowchart':{'curve':'basis','nodeSpacing':36,'rankSpacing':42},'themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
flowchart TB
    A["<b>Draft answer</b><br/>sentences with citations"]
    B["<b>Numbers</b><br/>match the cited cell or a recorded calculation"]
    C["<b>Small verifier</b><br/>does the passage support this sentence?"]
    D{"Supported?"}
    E["<b>Keep</b>"]
    F["<b>Remove or repair once</b>"]
    G["<b>Answer shown</b><br/>verified, partial, or abstained"]
    A --> B --> C --> D
    D -->|yes| E --> G
    D -->|no| F --> G
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    class A,B,D,E,F card;
    class C,G key;
```

**Fit.** A sub-billion-parameter checker fits beside the answer model and runs in tens of milliseconds per sentence, unlike a second pass through a 14B model. Docket's earlier spike showed that string matching cannot verify derived numbers, so the numeric check needs the calculation record from section 7.

**Recommendation.** Trial. First measure each checker against human-labelled sentences from Docket's own answers (the claim-level set in part 08), because published numbers do not transfer.

Sources: [compact fact-checker](https://arxiv.org/pdf/2404.10774), [encoder-based detector](https://arxiv.org/pdf/2502.17125), [open detector](https://huggingface.co/vectara/hallucination_evaluation_model), [independent benchmark](https://arxiv.org/html/2505.04847v2), [attribute first, then generate](https://arxiv.org/html/2403.17104v3), [interleaved reference and claim](https://arxiv.org/html/2407.01796v1), [attribution survey](https://arxiv.org/pdf/2508.15396).

## 9. Prompts

**Today.** Prompts are hand-written and tuned by reading failures.

**What is newer.** Automatic prompt optimisers run the pipeline on examples, read the traces of failures, and rewrite the prompts. The most recent reflective method reports gains of roughly 10 to 13 points over an earlier optimiser across its benchmarks, including an average +6 points on an 8B open model with far fewer runs than reinforcement-learning tuning. Its closest test to Docket is a retrieval-backed fact-verification task, not a document question-answering pipeline. **Primary.**

**Fit.** Docket already has the three things this needs: a scored gold set, recorded traces, and a failure classifier. The risk is over-fitting prompts to the synthetic sets, so the second corpus and a held-out split are mandatory.

**Recommendation.** Trial on the answer prompt and the follow-up rewrite prompt, after the model is chosen (optimised prompts are model-specific).

Source: [reflective prompt evolution](https://arxiv.org/pdf/2507.19457v2).

## 10. Reading documents

**Today.** One parser handles PDF and Word; spreadsheets and slides have their own readers. Vision reading of pages is built but off.

**What is newer.** Small vision-language parsers (around 1 billion parameters) now top the main document-parsing benchmark, ahead of pipeline tools. One guide lists the leader at about 96 on that benchmark's newest version, a second compact model at about 96 with a GPU and 86 on CPU, and a rewritten open-source converter at about 78; the parser Docket uses does not appear on that version's board. **Secondary**, from a single comparison, and different benchmark versions are not comparable.

**Fit.** Docket's corpus is mostly born-digital Word, spreadsheet and slide files, where text is already exact and a vision parser adds risk (a generated transcription is not verbatim evidence). The gain is on scans, photographed pages and complex tables.

**Recommendation.** Watch. Trial only as a second route for files where the current parser extracts little or no text, and keep its output marked as generated until verified, as part 02 already requires.

Sources: [parser comparison](https://adityamangal98.medium.com/docling-vs-marker-vs-mineru-the-ultimate-open-source-pdf-parser-benchmark-2026-which-is-best-a36ecbb6c6b1), [benchmark paper](https://arxiv.org/pdf/2412.07626), [parsing benchmark for agents](https://arxiv.org/pdf/2604.08538), [pipeline overview](https://github.com/dantetemplar/pdf-extraction-agenda).

## 11. Things to watch, not build

| Alternative | Why not now | What would change that |
| --- | --- | --- |
| Persistent model cache between questions | The model server Docket uses reuses a cache only for an identical prefix while the model stays loaded. Another runtime can save and restore that state to disk, but only manually. **Secondary** | Adopting whole-folder reads, where re-reading the folder per session would be the main cost |
| Page-image retrieval | Embeds page images directly and reports strong results on visually rich pages, but an independent study questions how well that generalises, storage is far larger than text vectors, and small-GPU behaviour is unproven. **Primary + secondary** | A corpus dominated by charts, forms or scans |
| Knowledge-graph retrieval | Indexing costs are high (tens of millions of tokens in one comparison), accuracy against plain retrieval is mixed, and a systematic study warns it can add noisy context. **Primary** | Questions that need relationships across many documents, on a larger corpus |
| Free agent loop | **Measured here** at 47% against 82% for the fixed path with the current model | A model that reliably uses tools, shown on the multi-step set |

Sources: [cache save and restore discussion](https://github.com/ggml-org/llama.cpp/discussions/18244), [prompt caching guide](https://leanpub.com/read/ollama/prompt-caching), [page-image retrieval](https://arxiv.org/pdf/2407.01449v1), [vision retrieval robustness study](https://arxiv.org/pdf/2505.05666), [when to use graphs](https://arxiv.org/pdf/2506.05690), [graph benchmark](https://arxiv.org/pdf/2506.02404).

## 12. Recommended target pipeline

```mermaid
%%{init: {'theme':'base','flowchart':{'curve':'basis','nodeSpacing':36,'rankSpacing':42},'themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
flowchart TB
    A["<b>Question in a folder</b>"]
    B["<b>Search</b><br/>full-text + vectors, wider pool"]
    C{"Numeric question on a sheet?"}
    D["<b>Run a query</b><br/>exact result with the rows used"]
    E["<b>Write the answer</b><br/>best model from the bake-off, optimised prompt"]
    F["<b>Verify each sentence</b><br/>numbers against cells, text against passages"]
    G{"Enough support?"}
    H["<b>Escalate once</b><br/>read the whole folder if small, else search wider"]
    I["<b>Answer</b><br/>verified, partial, or abstained with a reason"]
    A --> B --> C
    C -->|yes| D --> E
    C -->|no| E
    E --> F --> G
    G -->|yes| I
    G -->|no| H --> I
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    class A,B,C,E,G,I card;
    class D,F,H key;
```

This keeps the fast, cheap path for most questions and spends extra work only when a check fails. Each green card is one experiment away from a decision.

## 13. Order of work

```mermaid
%%{init: {'theme':'base','flowchart':{'curve':'basis','nodeSpacing':36,'rankSpacing':42},'themeVariables':{'primaryColor':'#F3F4F6','primaryBorderColor':'#E5E7EB','primaryTextColor':'#111827','lineColor':'#6B7280','fontFamily':'ui-sans-serif, system-ui, sans-serif'}}}%%
flowchart TB
    A["<b>Wave 1: settings only</b><br/>model bake-off · wider pool · whole-folder read simulated"]
    B["<b>Wave 2: small builds</b><br/>escalation path · purpose-built reranker · prompt optimisation"]
    C["<b>Wave 3: trust and numbers</b><br/>sentence verifier · query for spreadsheets · claim-level labels"]
    D["<b>Wave 4: only if needed</b><br/>written passage context · vision parser for scans"]
    A --> B --> C --> D
    classDef card fill:#F3F4F6,stroke:#E5E7EB,color:#111827;
    classDef key fill:#ECFDF5,stroke:#16A34A,stroke-width:1.5px,color:#111827;
    class B,C,D card;
    class A key;
```

Wave 1 needs no code and decides the model every later wave is tested with.

## 14. Constraints that shaped these judgments

- One 16 GB GPU, with the answer model using most of it; anything added must be small or run in turn.
- Local-only: no hosted models or services.
- Answers must cite stored evidence, and generated text is never treated as verbatim evidence.
- The index must stay rebuildable and the original files unchanged.
- The agent path is measured weaker than the fixed path with the current model.

## 15. Experiments that would decide each item

All follow part 08: three repeats, paired comparison against the recorded baselines, scratch data only, the original set must stay at full recall with no wrongful abstentions.

| ID | Question | Sets | Pass threshold |
| --- | --- | --- | --- |
| E9 | Does another installed model answer better? | Extended, hard numeric, multi-step | Net gain of at least 3 questions on the extended set with no regression on the original set; latency reported |
| E10 | Does reading the whole small folder beat searching? | Extended, hard numeric (corpora that fit) | Higher accuracy on the questions retrieval missed, at acceptable first-answer latency |
| E11 | Does the wider pool hold with the chosen model? | Extended, hard numeric | Recall gain kept, no accuracy loss |
| E12 | Does a purpose-built small reranker beat rank fusion? | Extended, hard numeric | Net gain of at least 3 on the extended set, under 2 seconds added |
| E13 | Does model-written passage context beat the deterministic line? | Both corpora, retrieval only first | Higher all-spans recall on both corpora |
| E14 | Do optimised prompts generalise? | Tune on dev, confirm on test and the second corpus | Gain on dev that survives on the held-out sets |
| E15 | Does a query stage fix numeric answers? | Hard numeric | Numeric accuracy up, wrongful abstention not up |
| E16 | How accurate is each small verifier on Docket's own answers? | Claim-level labels (to be built) | Agreement with human labels at or above the calibration target in part 08 |
| E17 | Does the vision parser help where text extraction fails? | A small set of scans and complex tables | More gold spans recovered, with output kept as generated |

## 16. What I could not verify

- Model sizes, rankings and benchmark scores for 2026 releases come from guides that disagree with each other; none was checked against a model card or a live leaderboard.
- No source benchmarks grounded question answering for the candidate answer models on hardware like this.
- The parsing-benchmark figures come from one comparison article.
- Whether the small verifiers run acceptably on this GPU beside the answer model is untested.
- First-answer latency and memory for whole-folder reads on this machine are estimates.
- Licences must be checked before adopting any model; at least one leading reranker is reported as non-commercial.

## Related

[05](05-query-understanding-and-retrieval.md) retrieval design and measured results, [07](07-citations-trust-and-abstention.md) the trust layer section 8 would implement, [08](08-evaluation-and-benchmarks.md) the experiment protocol and gold sets, [18](18-current-architecture.md) the current architecture.
