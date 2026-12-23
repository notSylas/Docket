# Docling native chunking: real-model before/after (qwen3:14b, PDF fixtures)

Illustration only: 3 questions per arm on look-alike synthetic fixtures. This is not an accuracy measurement and supports no accuracy claim.

## Selection and budget (fixed before any model call, from `raw/old_quality.json`, no model used)
The three pairs in `model_step_pairs.json` whose question is in the OLD path's `pdf_hybrid_top5.missed` list (the old path's deterministic fused retrieval, fake vectors, does not place the gold chunk in the top 5): r0-q0, r2-q2, r3-q0. The other three pairs were retrieved in the top 5 by the old path. Budget: 6 generations (3 x 2), cap 181 on a ledger of 175, one generation left for the lead. Caveat: the harness used fake vectors; the real run uses qwen3-embedding:0.6b, so "weakest" was judged on the harness, not on this run's actual ranks.

## Method
Two scratch libraries (`DOCKET_DATA_DIR` under the session scratchpad, never the real data dir) from the same 4 PDFs: flag false (36 chunks, 28 units) and flag true (32 chunks, 24 units). Ingestion ran with `ALPHA_GEN_CAP=175` (the current line count), so any generation would have been refused; none occurred (ledger stayed at 175; embeddings are not counted by the guard). Then `docket query "<question>"` once per question per library, no warm-up, cap 181. Each query consumed exactly 1 generation (ledger lines 176-181, by=docket, qwen3:14b), no retries or failures.

## Results (strict: gold figure alone, cited to the named report, no other report's figure)
| Question (gold) | Flag OFF | Flag ON |
|---|---|---|
| r0-q0 Northwind Northern Q3 (418) | partial: 418 cited to report_0 but also lists 469, 435, 452 for the other companies as if answers | correct: 418, cited report_0 |
| r2-q2 Pinecrest Eastern headcount (46) | false refusal ("no supported table operation") | false refusal (identical text) |
| r3-q0 Redwood Northern Q3 (469) | partial: lists 418, 469, 435, 452 (469 cited to report_3 but not singled out) | correct: 469, cited report_3 |

Tally: OFF 0 correct / 2 partial / 1 false refusal; ON 2 correct / 0 partial / 1 false refusal. No confident wrong answers in either arm.

| | OFF | ON |
|---|---|---|
| Generations per question | 1, 1, 1 (lines 176, 178, 180) | 1, 1, 1 (lines 177, 179, 181) |
| Cited chunk page | 1 | 1 |
| Cited chunk heading path | OFF cited chunk for report_0 was the title chunk; others under "1.1 Revenue by Region" | "1.1 Revenue by Region" (table chunk) |
| Bbox regions available on stored units | 0/28 | 24/24 |
| answer_status | not shown by the `docket query` text output; not captured | same |
| Wall time per query (s, indicative, shared box, model load state not controlled) | 35.0, 2.1, 24.6 | 11.3, 1.8, 10.6 |

Citations carry chunk ids and file names; page is on the chunk record (1 for all cited). A bbox is stored on the unit's locator under flag ON only; the CLI text answer does not display it, so "available" means stored, not shown to the user.

## Reading
- The two flag-ON gains (r0-q0, r3-q0) are the look-alike-entity case the retrieval report predicted: with OFF the model was given four companies' identical tables and answered with all four; with ON the retrieved evidence was the right company's table chunk and the answer was singular and correct. One run each; model nondeterminism was not sampled.
- r2-q2 failed identically in both arms before reaching text evidence: the table-operation path declined ("no supported table operation") and the answer is a false refusal. This is a table-planner limit unrelated to chunking; the flag did not change it. The fast path refused after a single generation.
- Fixture caveat: the fixtures are synthetic and built so that company identity lives only in a parent heading; real documents distinguish themselves more, where the old path would be expected to do better.
- Nothing here changes the recommendation in REPORT.md section 4 beyond: the model run is consistent with the flag helping on look-alike PDFs and not hurting on these three; default stays OFF pending a larger independent set.

Raw: `raw/model_step.jsonl` (question, flag, grade, ledger line, answer text). Ledger: `research/ledgers/docket-generations.jsonl` lines 176-181 (6 generations; 1 left of the 7 allowed).
