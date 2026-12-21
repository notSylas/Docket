# 28 - E6: model and inference optimization

Branch `feat/model-inference-e6` (from `feat/unified-engine` 53ebadc): `4814e39` (r09 fix + tests), `0bad474` (measurement harness, no data). Not merged or pushed. No production default changed. Raw logs: `local-archive/e6-model-inference-2026-12-02/` (git-excluded). Harness: `evals/e6_model_inference/`.

Grader is the assistant (not independent), against the E5/E1/E3 reference answers. N = 12 answer questions, 10 plan prompts, single run per config (two for qwen3:14b and gemma3:12b). Temperature 0.6 for answers, so wording and sometimes correctness vary run to run.

## 1. E5 blockers

**r09 (fixed).** E3 refused a PDF table-of-contents lookup because two columns share the heading SECTION. Under the unified route only, an `ambiguous_column` limitation now falls back to the text path when all of these hold: the table came from a non-CSV/XLSX file, and the operation is a read-back (`lookup`, `filter`). Every other limitation stays terminal (ambiguous_row, ambiguous_table, incompatible_units, missing_values, malformed_values, incomplete_data, unverified_data, summary_rows, too_large), as does any arithmetic over a duplicated heading and any CSV/XLSX table. Flag-off and non-unified behaviour is unchanged. Tests added to `test_unified_engine.py`: fallback for the PDF lookup; parametrised terminal refusals for all nine other codes; terminal for sum/average and for csv/xlsx; the helper is off outside the unified route. Real check in the scratch library: r09 now answers "page 10" with the correct citation (15.5 s), `fell_back_from: table`. Regression: 92 tests pass (unified 58, table query 34), plus query-service, table-rows and table-engine (233 passed; running `ingestion/` and top-level test files in one command errors on a missing `env` fixture, a conftest-scoping artefact, not a failure). Ruff: no new findings on the four changed files (identical counts against 53ebadc; the existing ones are in `service.py`, `tables/query.py` and the test file).

**b04 (diagnosed, not fixed).** The Fonterra initial-term clause (`6.1 ... Initial Term of five (5) years`) is correctly chunked and indexed (chunk `chk_c62b1f5f`, heading "6 Term and Termination"). The question names the contract "Master Supply Agreement with Fonterra (USA) Inc."; the file is `BELLRINGBRANDS...MASTER SUPPLY AGREEMENT.PDF`, and "Fonterra" occurs only in the party line, so E1 name resolution cannot map it to the file (route stays `text`). In the two-document question the clause ranks outside the 12 retrieved chunks (rank none); asked alone ("initial term of the Master Supply Agreement with Fonterra") it ranks 10th of 12 and the model answers "five (5) years" correctly. Generation is not the cause. Root cause: retrieval ranking plus no party-name alias in E1. A fix needs a party-name index for E1 or per-document retrieval for party-named files; not small or safe, so documented only.

**Coverage retry (could not be made to succeed honestly).** The retry never fires naturally because per-document evidence is guaranteed on the comparison and E2 adds cited clauses before the check. I exercised it for real on the scratch library: (a) 53 real clause numbers across three PDFs with structured evidence withheld, plus the natural case of numbers that are not clauses (a price "1.5%" or a page): the single retry fired every time, stayed inside the one document, and added a passage in 2 of 53 (PfHospitality 10.6 and 3.10); none of the added passages contained the clause, so the gap was reported and the answer abstained. The retry is bounded and safe, but a clause-number query through hybrid search rarely finds a numbered clause the structure record missed. No successful retry was produced. Output: `retry_sweep_structured_withheld.txt`.

## 2. Local inference environment

Ollama 0.32.15 (ROCm), RX 9070 XT 16 GB (idle ~1.0 GiB used by the desktop), server `OLLAMA_GPU_OVERHEAD=1 GiB`, flash attention auto, KV cache f16. Config: gen `qwen3:14b` (Q4_K_M, 14.8B, 9.3 GB), embed `qwen3-embedding:0.6b`, rewrite = gen model (think off, T 0, 128 tokens), vision `qwen2.5vl:7b`. `num_ctx 8192`, `num_predict 4096`, answer T 0.6, think on; table plan T 0, think off, 384 tokens. The app never sets `keep_alive` (Ollama default 5 min). `qwen3:14b` offloads 41/41 layers (weights 8.4 GiB, KV 1.25 GiB at 8192), 100% GPU, `ollama ps` 10 GB. The embedding model stays resident beside it (2.7 GB), so the production steady state is ~13.6 GB of 16 GB.

Typical answer call (qwen3:14b, ~2.5-4.7k prompt tokens): prompt eval ~2200 tok/s (1-2.4 s), generation 48 tok/s, median 406 output tokens of which ~300+ are thinking; load 1.4 s (warm page cache). Thinking dominates latency.

Prompt layout: static system prompt first (~450 tokens), then `Context:` chunks, then the question last. This is the right order for KV reuse.

## 3. Generation comparison (fixed captured evidence, 12 questions + 10 plan prompts)

Installed candidates considered: qwen3:30b (MoE, 18 GB), gemma3:12b, phi4:14b, deepseek-r1:14b, qwen3:8b. Chosen: qwen3:30b (largest quality step available) and gemma3:12b (different family, no thinking); the others were not run.

| Config | Fully correct /12 | Unsupported / misleading claims | Plan correct /10 | Abstention (abs1) | Gen latency median / max | Gen tok/s | Peak VRAM |
|---|---|---|---|---|---|---|---|
| qwen3:14b think on (baseline), run 1 | 11 | 2 (b04 effective date called the term; b05 absence claim) | 10 | correct | 10.8 s / 19.2 s | 48 | 11.1 GiB |
| qwen3:14b, run 2 | 11 | 0 | 10 | correct | 10.1 s / 17.8 s | 48 | 10.9 GiB |
| qwen3:30b think on | 10 (a01 drops the ERISA exception, b04) | 0-1 (b03 inference) | 10 | correct | 9.9 s / 32.1 s | 70 | 15.8 GiB (19 GB model, 20% on CPU) |
| gemma3:12b, run 1 and 2 | 11, 11 | 0 | 9 (s10 `lookup` for a list) | correct | 3.7 s / 7.7 s | 55 | 10.4 GiB |

All configs miss b04 (missing Fonterra evidence): none states that the term is not in the evidence. Peak VRAM includes ~1 GiB desktop. The qwen3:30b figure leaves no headroom and cannot co-reside with the embedding model; with it the real peak would force more CPU offload or model swapping (not measured). qwen3:30b is faster per token (MoE) but thinks longer (median 556 tokens) and spikes to 32 s. Gemma3 is shorter and mostly extractive (quotes), so it scores well on this clause-style set; that style fit is not evidence of better synthesis or of behaviour on hard multi-clause reasoning, which this set barely contains.

## 4. Inference optimizations (qwen3:14b, one variable each)

- **Prefix / KV reuse.** Identical request repeated: prompt eval 2.1 s to 0.03 s. Same document, different question: 0.05 s (the context prefix is reused). Different document with the same system prompt: 1.92 s versus 2.14 s cold (only the ~450-token system prefix saved, ~10%). Question placed first: no reuse (1.9 s). Conclusion: layout is already optimal; the gain appears only when consecutive questions retrieve an identical context in the same order, which ordinary follow-ups usually do not. Not worth engineering.
- **num_ctx.** 4096 silently truncates: the 4150- and 4715-token prompts were cut to 2050 tokens and the model then answered "does not include Section 4.2" (x02) and "does not specify" (a01), both wrong. 8192, 12288, 16384: same answers, same prompt-eval time, latency within noise; VRAM 10.1 (4096), 10.9 (8192), 11.6 (12288), 12.2 GiB (16384). Prompts reached 4.7k tokens plus ~0.4-0.9k output, so 8192 is adequate; no truncation was seen at 8192. Do not lower it. Raising it costs memory and gains nothing on this set.
- **Context trimming** (first K of ~12-17 ranked chunks): tokens fall 4150 to 2018 at K=5 (~50%), saving about 1 s of prompt eval at 2200 tok/s (the measured prompt times in the log are understated because trimmed prompts are prefixes of the previous run and hit the cache). Correctness: a02 flips to abstention at K<=5; r09 flips to a confidently wrong answer ("page 12") at K<=8; the rest hold. Total latency is dominated by thinking length, not context. Trimming is unsafe for a small gain. Not recommended.
- **Residency.** Cold load 1.45 s with a warm OS page cache (a tiny prompt: 1.56 s cold vs 0.06 s warm; long prompt 5.2 s vs 1.4 s). A true cold-disk load was not measured (no root to drop the page cache). Warm versus cold matters little unless idle past 5 minutes; keeping the generation model resident (`keep_alive`) would be cheap, but the embedding model already shares the card.
- **Thinking off (setting, separate from the model comparison).** Median 3.8 s versus 10.8 s, plans 10/10, but 10/12 on answers: a01 omitted the ERISA exception and b04 lost the Dolphins term. Same speedup as swapping to gemma3, without changing model, at some completeness cost on this set. The biggest lever available.

## 5. Verification model (E4)

Nothing suitable is installed in Ollama (no NLI, entailment or reranker model). The only related model is a cached `BAAI/bge-reranker-base` (XLM-R base, 278M, MIT) in `/home/pc/docket-ea1/hf`, left from an earlier retrieval experiment. It is a relevance scorer, not NLI. Offline CPU probe on the E4 sample (claim versus its cited passages): the 4 real incorrect claims scored 0.2, 5.1, -9.2 and -10.2; the 28 correct claims ranged -7.6 to 10.1 (median 4.4). Nine of 28 correct claims scored below 0, so no threshold isolates the errors (no model reaches useful separation): as expected, because the wrong claims are on-topic misreadings of correct-looking text. Not a viable verifier. A real NLI cross-encoder (for example a DeBERTa-v3 MNLI/ANLI-class model of 180-440M parameters, several permissive-licence variants exist) or a small instruct model is the candidate class; it would need a download, a torch+transformers dependency or an Ollama import, sentence-level claim/premise pairing, and a labelled set larger than 4 real errors. Not downloaded or integrated; semantic verification stays off.

## 6. Recommendation

- Keep qwen3:14b as the default generation model: it gives 11/12 with the full citation behaviour at 11 GiB, and nothing installed was clearly more accurate. qwen3:30b does not fit the 16 GB card with the embedding model, is no faster end to end, and has a 32 s tail. gemma3:12b matches accuracy on this extractive set at 3.7 s but needs a broader test (multi-clause synthesis, table narrative, abstention) before it can be considered; its plan check missed one list query.
- Keep `num_ctx` 8192; do not trim context; do not engineer prefix caching.
- Highest-value follow-up: evaluate answer-think off (or a per-question-type rule: off for single-clause lookups, on for comparisons) on a larger set, since it removes about two thirds of latency; measure completeness loss first.
- Investigate a purpose-built entailment model separately for E4; the cached reranker is not it.
- Fix the b04 class (party-name aliases in E1) separately; it is a retrieval gap, not a model gap.

## Caveats

Assistant grader, 12 questions, single or double runs, temperature 0.6 nondeterminism (the same qwen3:14b config flipped an unsupported-claim count between runs), peak VRAM includes ~1 GiB of desktop, cold-disk load not measured, qwen3:30b co-residency with the embedding model not measured, E5 retry never produced a successful add.
