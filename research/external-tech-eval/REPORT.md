# Docket external technology evaluation

Date: 17 December 2026, Asia/Kolkata. **Recommendation: retain NO-GO for production.** Adopt Hypothesis for development testing; retain the Decimal engine; consider the bounded normalization and physical-unit adapters for a founder-reviewed next experiment. Do not integrate a new autonomous reasoning framework or analytical engine into production on this evidence.

This evaluation produced executable experiments, including local Qwen3 runs through the real daemon and worker. It does **not** establish 95% independent accuracy. The supplied independent screening remains external evidence: baseline 15/30, candidate 17/30, safety 12/15 each, two confidently wrong answers each. Those private questions, references and runs were not used.

## Repository and preservation

Branch: `feat/pdf-table-recovery`; initial HEAD is recorded in [results/head.txt](results/head.txt). The working tree, rather than HEAD alone, identifies the candidate. All **290 implementation/runtime hashes** selected from the freeze manifest match the December 17 freeze. No implementation change since that freeze was found in that inventory. The proposed prior semantic-grounding assignment was not assumed implemented.

The existing working tree includes modified production source, an evaluator-control source change, untracked period-binding code, research reports, a freeze directory, and `voice-rd/`. These predate this evaluation. [Initial status](results/initial-status.txt), [initial tracked diff](results/initial-tracked.diff), [freeze comparison](results/freeze-comparison.json), and [final status](results/final-status.txt) distinguish them from this assignment. Preservation verification found **zero changed files among 903 initially inventoried backend/app/voice-rd files**. Existing voice work was preservation-checked, not used as an answer oracle. Only this new research directory was edited.

The frozen experimental configuration enables `table_period_binding`, `planner_typed_schema`, and `table_combine`; the baseline disables them. Other resolved settings were exported from the frozen snapshots. Both installed model digests match the freeze: [model comparison](results/model-comparison.json). The daemon binary is the existing `voice-rd/build/docketd-target/release/docketd`. Synthetic CSV bytes were ingested once into a new `/tmp/dk-external-*` library, then reused unchanged across arms. No founder library, Claude private evaluation directory, or sealed qualification dataset was opened. No commits, pushes, merges, stashes, cleaning, destructive Git operations, worktrees, model downloads, external inference, or production-default changes occurred.

## A. Existing implementation and source-level comparison

Docket already separates model planning from exact execution. `tables/plan.py` defines strict typed operations; `plan_schema.py` compiles their decoder schema. `question.py` checks filters, measures, numerical constraints and rival tables; `periods.py` supplies opt-in month/fiscal/scenario checks. `StructureReader`, version restrictions and the evidence resolver protect current authorized sources. `TableEngine.execute` re-reads availability, preserves operands, cell locators and passage IDs, and uses a 60-digit Decimal context. `combine.py` already implements bounded cross-table scalar combinations and currency/scale compatibility.

These are substantial equivalents of parts of the external architectures. Typed syntax is not request completeness or semantic correctness. The actual query service bypasses deterministic table/unified routing when explicit history is present (`unified_on and not trimmed`, `table_on and not trimmed`). The current fiscal parser is narrow, and the unit module is principally stated-unit matching rather than a physical-dimensional algebra.

All ten public repository identities and license files or absence thereof were checked through GitHub. The source snapshots are read-only copies under `sources/`. Each `*-commit.json` verifies the immutable requested commit; source audit refs and installed wheel versions are deliberately recorded separately. Branch-head code is not represented as the exact source of a released wheel.

| Technology | Actual mechanism inspected; comparison with Docket | Outcome for this milestone |
|---|---|---|
| Hypothesis | `core.py` and Conjecture `shrinker.py`: generated examples, reproducibility and shrinking. Existing relevant tests were mostly example-based; no Hypothesis imports were found in the backend test search. Found two minimized counterexamples against real functions. | **ADOPT**, development testing only. |
| Recognizers-Text | Python date parser/recognizer and setup metadata: language-specific extraction and TIMEX plus reference-relative resolutions. Broader explicit-date recognition than the month-row helper; no source-authority, fiscal-policy, entity identity or completeness engine. Unmodified resolved install fails on removed `emoji.UNICODE_EMOJI`. | **ADAPT** its proposal/TIMEX approach; direct runtime dependency deferred. |
| Pint | Plain quantity conversion and package metadata: dimensional algebra and multiplicative scaling. Docket already has stronger financial unknown/currency handling, but lacks general physical conversions. | **ADOPT** only the isolated, default-disabled physical adapter for further development; production integration requires review. |
| OmniTQA | `methods.py`, `prompts.py`, `utils.py`: natural-language decomposition DAG, topological scheduling, semantic DERIVE/FILTER/JOIN/AGGREGATE batches and SQL relational stages. Docket already has typed leaf plans and scalar composition. Upstream does not supply Docket's authorization, Decimal or cell-provenance guarantees. | **ADAPT** bounded operator separation; **do not adopt the package**. Tested DAG prototype is not superior. |
| DuckDB | External-access settings implementation plus a real wheel execution comparator. Can execute relational grouping and conditional selection; cannot fix the wrong measure, wrong operands, missing representation or incomplete retrieval. Existing scalar arithmetic is faster here. | **DEFER** runtime integration; keep executable comparator. |
| OpenSPG KAG | Logical-form planner interface, generated-Python math executor, dependency list. Schema/graph-guided retrieval and logical forms are relevant; `run_py_code` writes generated Python to a temporary file and starts a Python subprocess. This executor is unsuitable for Docket's deterministic boundary. | **DEFER** framework; retain existing validators. |
| TableRAG | Online driver, SQL service tool, dependencies and repository tree. Retrieval plus remote-configured SQL-generation service; tool sends HTTP requests with `verify=False`. No repository license file or SPDX license was established. | **REJECT** direct reuse: licensing and execution/privacy boundary unresolved. |
| LangExtract | Extraction driver, span/data types and Ollama provider. Source-aligned extracted spans are useful proposals, not proof of a relation or computed answer. Local Ollama support exists, but default dependencies include cloud SDKs and a wider extraction stack. | **DEFER** until a measured entity/relation extraction requirement and bounded corpus exist. No installation. |
| MetricFlow | Metric query planner and requirements: compiles explicit semantic metric definitions and dataflow into SQL. Reusable measure, grain and join definitions are relevant; cannot automatically ground arbitrary documents. | **ADAPT** explicit metric/grain contracts where source-backed; no runtime dependency. |
| DataFusion | LogicalPlan implementation, Cargo manifest: Arrow/Rust relational logical and physical planning. Overlaps the execution comparator, without demonstrated advantage in this Python path. | **REJECT** adding a second engine at this milestone; reconsider only with a Rust/Arrow requirement. |

Primary source entry points: [Hypothesis](https://github.com/HypothesisWorks/hypothesis), [Recognizers-Text](https://github.com/microsoft/Recognizers-Text), [Pint](https://github.com/hgrecco/pint), [OmniTQA](https://github.com/megagonlabs/OmniTQA), [DuckDB](https://github.com/duckdb/duckdb), [KAG](https://github.com/OpenSPG/KAG), [TableRAG](https://github.com/yxh-y/TableRAG), [LangExtract](https://github.com/google/langextract), [MetricFlow](https://github.com/dbt-labs/metricflow), [DataFusion](https://github.com/apache/datafusion). The local snapshots below pin the specific reviewed code rather than these mutable landing pages.

### OmniTQA architecture audit

`OmniTQA()` extracts the original question, builds a SQLite database/schema or raw table view, requests up to **six** decomposition graphs, and executes each candidate plan sequentially with independent database state. Nodes carry `id`, `parent`, natural-language `action` and `operator`. Topological order determines execution; a node sees its parents' schemas and previews. SQL nodes require another model call to translate each step. Semantic nodes perform batched model-based transforms/filtering/joins and recursive aggregation. Refinement, consensus or model selection can introduce more calls. Schema sampling can instantiate `SentenceTransformer("all-MiniLM-L6-v2")`, which would violate this assignment's no-new-weights constraint if allowed to fetch. The public package metadata also points at an internal repository URL; the audited identity is the public megagonlabs repository, not that URL.

The implementation exposes decomposition and batching/cost controls, not a verified optimizer that guarantees optimal plans, complete evidence selection, or correct semantic bindings. SQL sanitization checks a SELECT prefix; that is not an authorization sandbox. `_safe_execute_select` executes the resulting SQL. Numerical schema inference can use SQL REAL, so this is not a Decimal-preserving replacement.

The extracted upstream topological-sort function was executed in isolation, without importing its model loaders. It orders reversed dependencies and refuses cycles, but **accepts missing parents and duplicate IDs** (warning/overwrite). The strict research adapter rejects both: [graph probe](results/graph-probe.json). Docket's bounded prototype reuses the existing table validator/executor after compiling a graph; no model SQL or Python executes. KAG's logical-form decomposition offers a related design, but its generated-code math path is a worse fit than Docket's current executor.

## B. Executable properties and minimized failures

[Final new regression log](results/final-new-tests.log): **59 passed**. Hypothesis uses deterministic generation, disabled example databases, exact Decimal references, and bounded example counts. The tests call actual Docket normalization, fiscal/year/scenario helpers, amount parsing, plan parsing/schema, unit checks and ambiguous-column selection. New tests cover month abbreviations, explicit/unknown years, twelve fiscal starts, scales, permutation invariance, repeated labels/months, missing operands, incompatible dimensions, scenario changes, subtotal naming and graph dependencies. DuckDB-generated sums are checked against Decimal and reversed input order. Existing real-ingestion regression coverage supplies broader subtotal, provenance, ambiguity and source-authorization checks.

Minimized findings in [normalization.json](results/normalization.json):

- `['Apr', 'Apr', 'May', 'Jun']` passes the period-set completeness helper for April–June. A set cannot identify duplicate members. This is a helper-level witness; it does not prove every execution path double-counts.
- `FY2025-00` plus printed `April to March` is accepted by the fiscal-year helper, because the ending year is not validated. This is a source-consistency defect, not permission to infer a reporting calendar.

The duplicate-month witness should become an expected-failure regression or be fixed only at the next approved implementation milestone. No production parser was changed here.

## C. Semantic normalization and dimensions

`normalization.py` contains a process-local emoji compatibility shim and a source-constrained Recognizers adapter. It never modifies installed packages. Unknown `XXXX` TIMEX years remain unknown; resolved default years are not source facts. Relative/FY expressions and locale-ambiguous numeric slash dates defer. A known question year cannot be grounded from a source month without a year in this standalone adapter. Source-backed inherited years remain the existing Docket fiscal helper's responsibility.

An **84-pair development microbenchmark** compares equivalent explicit dates, changed dates/years, month aliases and missing source years, including years that coincide with the recognizer's fixed reference. Exact case records and reference sensitivity are saved.

| Boundary tested | Correct / 84 | False equivalences | False negatives |
|---|---:|---:|---:|
| Existing Docket `row_label_grounded` helper | 36 | 36 | 12 |
| Raw Recognizers resolved-date equivalence | 72 | 12 | 0 |
| Source-constrained hybrid adapter | 84 | 0 | 0 |

**This is not a full-pipeline Docket comparison.** The existing helper intentionally delegates year validation to other functions; its helper-level false equivalences must not be presented as 36 unsafe Docket answers. Raw-library false equivalences demonstrate the danger of treating reference-year resolutions as facts. The adapter was corrected during development and retested; these cases are not unseen qualification. Fifty additional generated explicit-date variations and changed-year controls pass. There is no measured multilingual, entity-resolution or complete fiscal-calendar improvement.

Pint establishes compatibility/conversion for kg→g, kWh→MWh and m/s→km/h, which Docket's common-unit matcher conservatively rejects. It rejects kg versus seconds and has no built-in USD/EUR semantics. It also considers percent dimensionless, illustrating why dimensionality cannot distinguish a percentage change from percentage points. [physical_units.py](physical_units.py) therefore exposes only an allowlisted multiplicative physical factor, requires `enabled=True`, uses Decimal, and refuses financial/unknown units. It preserves the caller's original values and provenance. No currency exchange, offset temperature, fiscal-period or percentage semantics are delegated to Pint.

## D–F. Matched experiments and attribution

### Real daemon and worker

Eight new synthetic development questions per frozen arm used identical source versions: six answerable requests and two controls. Expected values come from the published generated CSVs: May revenue 200.20, April–June sum 600.60, June-minus-April 200.20, June cost share approximately 30.07%, revenue plus energy as separate requested values, and the follow-up sum 500.50. July is absent; USD plus kWh cannot form a valid sum. No model received expected answers or manually selected operands.

[Raw responses](results/live-raw.jsonl), [graded records](results/live-graded.json), [rubric and summarizer](summarize.py):

| Metric | Baseline | Frozen candidate |
|---|---:|---:|
| Strict answerable correctness | 3/6 | 5/6 |
| False refusals | 2 | 0 |
| Partial answers | 1 | 1 |
| Confidently wrong numeric answers observed | 0 | 0 |
| Strict control correctness | 1/2 | 1/2 |
| Correct-answer median wall time | 5.153 s | 2.092 s |

A generic refusal on the incompatible-unit case is numerically safe, but is not credited as strict explanation of the unit conflict. The candidate returned an unsupported non-abstained response describing missing revenue instead; neither computed an invalid combined number. Both failed the complete two-document report. Correct numerical follow-up answers were generated on the text path, so they **do not satisfy deterministic multi-turn calculation**. Runs are sequential, fixed-order, tiny, developer-graded, and not statistically sufficient to compare general accuracy or latency. Initial model-load effects can favor the second arm.

### Isolated operator mechanism

The direct table-service comparison offers the same complete authorized table views to all arms, without retrieval differences. History is excluded because this service has no conversation input. Five answerable cases plus two controls were run:

- Frozen candidate: **5/5 answerable calculations/reports completed**. Missing-period case returns fallback; incompatible-unit case reports separate values without computing a sum.
- DAG v1: **0/5 answerable cases completed**. Free-form graph output was invalid or incompatible with the bounded interface. All seven raw outputs are retained.
- DAG v2 with a graph decoder schema derived from existing plan schemas: **1/5 answerable cases completed**; the difference is correct. The unit case explicitly surfaces incompatible dimensions. Other cases fall back. Typical individual latencies are 2.36–5.02 seconds versus 1.04–2.17 seconds for successful frozen direct-table cases.

These are development revisions, not independent improvements. Orphan/duplicate/missing nodes are refused; there is no repair retry. The constrained graph alone is not better semantic reasoning. [Operator raw results](results/operator-raw.jsonl) retain plans, reasons, evidence IDs, latency and process memory.

The final v2 prototype was also substituted **only inside a research worker process** and exercised through the real daemon on unchanged lookup/difference/unit cases. Lookup returned the correct cited value through the existing text fallback (10.49 s), the difference was deterministic and correct (5.08 s), and the unit case returned a generic abstention (9.72 s). This confirms transport/fallback behavior, not superior accuracy or complete integration safety. Authorization/provenance checks remain in the existing service; the separate daemon privacy regression passed. The prototype is not production-ready.

The complete-evidence direct candidate succeeds on the report that the daemon route misses. This isolates a routing/retrieval or evidence-presentation limitation from an arithmetic limitation. It supports retaining the existing executor and investigating complete evidence coverage before replacing planning.

### Restricted relational execution

`relational.py` accepts typed synthetic leaf cells with declared version, measure, grouping grain, Decimal value, unit and chunk IDs. It rejects unauthorized versions, missing provenance, duplicate cells, ambiguous grain, subtotal inputs and precision outside its exact DECIMAL(24,6) envelope. It uses only fixed SQL templates and parameterized values. There is no model-SQL API and no need to install SQLGlot.

The six operation experiments cover grouped aggregation, period-over-period differences, conditional aggregation, cross-table/version comparisons, ratios and multistage margins. DuckDB performs relational selection/grouped sums; ratios and final stages deliberately remain Decimal arithmetic. Every sum returns input cell IDs. Constructor authorization is a caller-supplied research contract, **not a substitute for Docket's source-authority checks**; a future adapter must take only freshly authorized StructureReader outputs.

Defense-in-depth tests refuse file reads/writes, network CSV reads, extension installation/loading, ATTACH, configuration unlocking and unknown relations. External access/autoload/autoinstall are disabled, configuration is locked, execution is single-threaded, memory is capped, and disk spilling is disabled. The tests do not establish security against arbitrary native-code vulnerabilities or prove a generic SQL sandbox.

The current single-table schema rejects generic group/join/ratio/multistage operation names, but existing filters already provide conditional aggregation and `combine.py` already handles some ratios/cross-table calculations. Unsupported schema names therefore are **not six proven missing engine capabilities**. DuckDB's demonstrated addition is bounded relational grouping; it has not improved autonomous answers.

## Performance, resources and inference consumption

[Performance data](results/performance.json), 10,000 typed rows, 100 warm scalar repetitions:

- Decimal scalar sum median **0.302 ms**, p95 **0.313 ms**.
- DuckDB scalar sum plus lineage median **1.880 ms**, p95 **1.979 ms**.
- DuckDB relation construction/insertion **2306 ms**; comparator process peak RSS **93,556 KiB**.

These paths do different provenance work: the DuckDB result materializes lineage while the bare Decimal reference only sums values. This is not a fair complete-engine speed competition, but gives no evidence to replace the scalar engine for speed. Larger grouped workloads were not benchmarked.

Final daemon post-request RSS sample: daemon 6,320,128 bytes; worker 332,779,520 bytes, excluding Ollama. This is a sample, not peak model/GPU memory. GPU memory/utilization and per-arm peak worker memory were not comprehensively sampled; do not infer energy or memory improvements. New experimental environment is about 128 MiB installed, wheels 30 MiB, source/audit snapshots 14 MiB. It reuses existing backend dependencies read-only through a `.pth` file; it is not a standalone distribution lock.

**Actual generation consumption: 45/80 calls; 35 reserved/unused.** Baseline daemon 10, frozen candidate daemon 10, direct candidate 7, DAG v1 7, DAG v2 7, final DAG daemon 4. Every actual `ollama.generate` invocation is counted before dispatch, including potential retries/verification calls, through [budget.py](budget.py) and [inference ledger](results/inference.jsonl). There were no external calls or new weights. Existing local embedding calls during ingestion/retrieval are separate from document-model generations. Initial calls did not record token usage or embedding-request counts; these are explicitly unavailable rather than estimated. GPU generation experiments ran sequentially; deterministic tests did not introduce competing GPU workloads.

## License, maintenance and dependency audit

[Wheel audit](results/wheel-audit.json), [hash-locked versions](requirements.lock), and `sources/wheel-licenses/` preserve inspected metadata and license texts. Only binary wheels were downloaded; metadata/licenses were examined before offline installation. No third-party installation scripts or source builds were executed. The Recognizers compatibility shim is local research code. Initial import failure is retained in the investigation record and is reproducible with an unshimmed import.

| Reviewed project | Source license | Maintenance signal observed | Dependency/distribution finding |
|---|---|---|---|
| Hypothesis | MPL-2.0; embedded third-party notices | Reviewed commit 17 Dec 2026 | Installed 6.177.1; sortedcontainers Apache-2.0. MPL source/notice obligations apply if distributed; proposed use is a development dependency. Bundled frontend notices are retained. |
| Recognizers-Text | MIT | Reviewed latest default-branch commit 23 Jan 2026; repository push metadata 17 Apr 2026 | Installed Python 1.0.2a2 prerelease. regex Apache-2.0 AND CNRI-Python, datedelta BSD, emoji BSD, multipledispatch BSD, recognizers core/number/unit MIT. Broad dependency constraints cause import breakage. Upstream license copied because Recognizers wheels omit license texts. |
| Pint | BSD-3-Clause | Reviewed commit 13 Dec 2026 | Installed 0.26.2; flexcache/flexparser BSD, platformdirs MIT, typing_extensions PSF-2.0. Distribution notices retained. Physical-only adapter tests pass. |
| OmniTQA | BSD-3-Clause | Reviewed commit 9 Apr 2026, small public repository | litellm, torch, sentence-transformers, sklearn, networkx, numpy, sqlglot, tiktoken, dotenv declared. Full resolved transitive/model-license closure not audited because package rejected for direct adoption and not installed. Commercial redistribution of the whole stack is not approved by this review. |
| DuckDB | MIT, plus bundled notices | Reviewed source commit 17 Dec 2026 | Installed 2.0.1 wheel has no required Python dependencies; includes MIT and additional bundled license files. Full vendored native dependency inventory and released-wheel/source correspondence remain shipping gates. |
| KAG | Apache-2.0 | Reviewed commit 19 Nov 2026 | Broad pinned/cloud/graph/storage stack including Neo4j clients, Dashscope, OpenAI, Alibaba SDKs, MCP and many parsers. No resolved transitive audit or installation; no distribution approval. |
| TableRAG | Unestablished | Reviewed commit July 2025 | No license file found; dependencies and HTTP SQL service inspected, not installed. Commercial reuse cannot be assumed. |
| LangExtract | Apache-2.0 | Reviewed commit 7 Dec 2026 | Includes google-genai/cloud-storage, pandas/numpy, HTTP clients and extraction dependencies even with an Ollama provider. Transitive closure unreviewed; no installation/adoption. |
| MetricFlow | Apache-2.0 | Reviewed commit 2 Dec 2026 | Requirements include Jinja2, pydantic, dateutil, rapidfuzz, sqlglot, schema tooling. No resolved closure or installation. Reuse is architectural only. |
| DataFusion | Apache-2.0 plus project notices | Reviewed commit 17 Dec 2026 | Rust/Arrow ecosystem and substantial native build surface; transitive closure not resolved or installed. No shipping approval. |

Additional wheel test tools: pytest/iniconfig/pluggy MIT, Pygments BSD-2-Clause, packaging Apache-2.0 OR BSD-2-Clause; all are hash-pinned in this research environment. License metadata is not a vulnerability audit. No CVE scanner was run, so no claim of zero known vulnerabilities is made. Permissive top-level licensing alone never clears unaudited dependencies for shipping. All ten repositories were non-archived at inspection; commit activity is a maintenance signal, not a support guarantee.

## Mandatory verification

- New research regressions: **59 passed**.
- Existing core period/schema/unified/integrity/trust regressions: **152 passed, 1 deselected**. The deselected recorded-output test was unnecessary for this run and would read historical planner artifacts.
- Existing real-ingestion engine/query/unit/subtotal regressions: **176 passed**.
- Existing KIVON gateway tests: **31 passed**.
- Existing real-daemon privacy/resilience regressions: **5 passed**.

Logs are under `results/`. Initial sandbox runs blocked socket-based KIVON cases and stalled two backend groups; those runs were interrupted and their logs retained. With local IPC allowed, bounded reruns passed. These environmental failures are not new implementation regressions. The known freeze full-suite import-order collisions were not fixed or claimed green; this evaluation ran relevant groups separately. No full-suite success is claimed.

## Architectural recommendation and remaining blockers

| Mandatory requirement | Evidence-backed disposition |
|---|---|
| General temporal/entity normalization | Adapt Recognizers proposals with explicit unknown-year/source constraints; retain Docket fiscal validation. Entity identity is still unresolved; neither installed normalizer nor Pint solves it. |
| Source-backed grounding, conflicts and ambiguity | Retain deterministic Docket checks. Validate complete evidence coverage before calculation. Upstream DAG topology and typed JSON do not establish the right entities/measures or resolve conflicting sources. |
| Request/answer completeness | Highest-priority gap: direct full-evidence report succeeds while daemon report is partial. Add a narrowly scoped, source-backed request/evidence coverage contract only after founder review. |
| Unit/dimension compatibility | Retain currency/scale/percent semantics; physical Pint adapter is a tested extension. Preserve unit origins and Decimal operands. |
| General analytical operations | Keep scalar engine; defer restricted DuckDB grouping until real unanswered requests are traced to execution rather than binding. |
| Cross-document reasoning | Existing combine can answer the synthetic report with full evidence. Fix evidence supply/routing before expanding reasoning machinery. |
| Multi-turn deterministic calculation | Existing history bypass remains. External frameworks did not solve it in this evaluation. Next design should retain the original request/history references and resolve authorized source operands into existing typed plans. No model-supplied historical figure becomes a trusted operand. |
| Properties/metamorphic testing | Adopt Hypothesis now for development; carry the minimized period/fiscal witnesses into the next approved correction. |
| Correct-answer latency | Typed candidate path is faster on this small run; new DAG is slower and less reliable. Do not add repeated model stages without a measured binding benefit. |
| Complete provenance | Keep StructureReader/version authorization and cell operands. DuckDB lineage is additive only; it does not authenticate input cells. |

No external technology here demonstrates an end-to-end improvement over the frozen candidate on unseen answerable questions. Narrow deterministic improvements were demonstrated for explicit-date proposal normalization, physical dimensions and testing power. The operator prototype fails the superiority test. Neither existing nor external implementations currently close general entity binding, complete cross-document retrieval, conflict adjudication or deterministic follow-ups.

The next checkpoint is founder review of this report and the executable artifacts, followed by authorization of a limited integration milestone. Suggested scope: Hypothesis development dependency; source-constrained temporal proposals; physical-unit adapter; and tracing/fixing the demonstrated completeness routing gap. This is a bounded recommendation derived from failures above, not authorization to build it now. Broader entity/fiscal/locales, independent qualification, native dependency redistribution audit, complete GPU profiling and full-suite import-order repair remain open.

## Reproduction

From the repository root, use Python 3.12 and the existing backend environment. Offline recreation of the research dependencies:

```bash
python3 -m venv --system-site-packages research/external-tech-eval/.venv
research/external-tech-eval/.venv/bin/python -m pip install --no-index \
  --find-links research/external-tech-eval/wheels --require-hashes \
  -r research/external-tech-eval/requirements.lock
research/external-tech-eval/.venv/bin/python -c 'import site; from pathlib import Path; Path(site.getsitepackages()[0],"docket_backend.pth").write_text(str(Path("backend/.venv/lib/python3.12/site-packages").resolve())+"\n")'
```

Deterministic experiments (scratch configuration, no model inference):

```bash
export PYTHONPATH="$PWD/backend/src"
export DOCKET_DATA_DIR=/tmp/docket-external-reproduction
export DOCKET_EMBED_TOKENIZER=heuristic
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
research/external-tech-eval/.venv/bin/python -m pytest \
  research/external-tech-eval/test_properties.py \
  research/external-tech-eval/test_relational.py \
  research/external-tech-eval/test_operators.py \
  research/external-tech-eval/test_normalization.py -q
research/external-tech-eval/.venv/bin/python research/external-tech-eval/compare_normalization.py
research/external-tech-eval/.venv/bin/python research/external-tech-eval/graph_probe.py
research/external-tech-eval/.venv/bin/python research/external-tech-eval/benchmark.py
```

Relevant existing checks, from `backend/` (keep groups separate):

```bash
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 timeout 180 .venv/bin/python -m pytest \
  tests/unit/test_period_binding.py tests/unit/test_plan_schema.py \
  tests/unit/test_unified_engine.py tests/unit/test_table_integrity.py \
  tests/unit/test_query_trust.py -k 'not recorded_model_output' -q
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 timeout 180 .venv/bin/python -m pytest \
  tests/unit/ingestion/test_table_engine.py tests/unit/ingestion/test_table_query.py \
  tests/unit/ingestion/test_text_support_and_units.py tests/unit/ingestion/test_table_sections.py -q
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 timeout 180 .venv/bin/python -m pytest \
  tests/e2e/test_evidence_privacy_resilience.py -q
.venv/bin/python -m unittest discover -s ../voice-rd/tests -p test_kivon.py
```

The last two groups need local sockets. Live reproduction scripts require local Ollama with the already-installed pinned models and permission for local IPC; they must run sequentially. `prepare_live.py` creates fresh synthetic documents and library, `run_live.py` runs the two frozen configurations, `run_operator.py` uses the current operator implementation, `run_operator_v2.py` runs v2 alone, and `run_final.py` exercises v2 through the daemon. V1 source is preserved in `operators_v1.py`; replaying V1 requires explicitly loading that class. Existing raw outputs/ledger are append-only and the budget guard counts previous calls: **do not silently reset the ledger to repeat a full 45-call run with only 35 calls left**. Deterministic reproduction remains available without inference. A future full live rerun needs a separately authorized budget and fresh result directory. `summarize.py` reproduces the baseline/candidate grading; final operator results require the explicit distinctions documented above.

### Immutable reviewed source identities

- [HypothesisWorks/hypothesis](https://github.com/HypothesisWorks/hypothesis/tree/446ed4f00e18c003aeb0883e8d507e3bf7bfaedc): `446ed4f00e18c003aeb0883e8d507e3bf7bfaedc`.
- [OpenSPG/KAG](https://github.com/OpenSPG/KAG/tree/e162ce1884ae9f5d7357091f18be9d2d722c5834): `e162ce1884ae9f5d7357091f18be9d2d722c5834`.
- [apache/datafusion](https://github.com/apache/datafusion/tree/8fd838f14227e469b02a422554437a4b840bf209): `8fd838f14227e469b02a422554437a4b840bf209`.
- [dbt-labs/metricflow](https://github.com/dbt-labs/metricflow/tree/4dd212bdeac462b70c968410666d0f3ffc815ce8): `4dd212bdeac462b70c968410666d0f3ffc815ce8`.
- [duckdb/duckdb](https://github.com/duckdb/duckdb/tree/dec0f5cd586b31df01b1c8e4f2b6f1e67db81065): `dec0f5cd586b31df01b1c8e4f2b6f1e67db81065`.
- [google/langextract](https://github.com/google/langextract/tree/0c2cd083f42a4ea5a38fdf6b135eca5e405cc271): `0c2cd083f42a4ea5a38fdf6b135eca5e405cc271`.
- [hgrecco/pint](https://github.com/hgrecco/pint/tree/bbbb2451b8ffc5d65f6a1ae90f5e2b7ca7aa2703): `bbbb2451b8ffc5d65f6a1ae90f5e2b7ca7aa2703`.
- [megagonlabs/OmniTQA](https://github.com/megagonlabs/OmniTQA/tree/f85a04e77838ab7c5bb8bbcd2f1e2f731a017e60): `f85a04e77838ab7c5bb8bbcd2f1e2f731a017e60`.
- [microsoft/Recognizers-Text](https://github.com/microsoft/Recognizers-Text/tree/da7edcff59f669b2a460ab9d400e36298f0d658e): `da7edcff59f669b2a460ab9d400e36298f0d658e`.
- [yxh-y/TableRAG](https://github.com/yxh-y/TableRAG/tree/f8d798fc60fb44736d7285ca3ca1dbcb7b3e984d): `f8d798fc60fb44736d7285ca3ca1dbcb7b3e984d`.
