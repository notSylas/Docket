# R2 preregistration (frozen before any held-out generation)

Hashes of the frozen files are in `results/freeze.sha256`. Held-out results are not used to change cases, scorer, prompts or settings.

## Settings
qwen3:14b, temperature 0, seed 7, num_ctx 8192, num_predict 512, thinking off. No retries. A case with a record is never re-run.

## Sets
| Set | Cases | Use |
|---|---|---|
| dev (bakery world) | 8 | calibration only |
| held-out (kiln world) | 45, of which 23 context-dependent | interfaces A, B, C |
| regression (RC02 founder session) | 6 | reported separately, not held-out |
| multi-step | 20 scenarios x 3 paraphrases | task outcomes |

The held-out cases were written by the same author as the harness. They are unseen by the model and unused for tuning, not independent.

## Comparisons
- A existing gateway rules and intent call; B native function calling; C schema-constrained. B and C share system prompt, tools, history (last 3 turns) and settings. C also carries the tool list and answer format in the system prompt.
- A is compared on tool or route choice only, on cases whose primary expected tool it can express (reply, documents, inventory, calculator, pending approval).
- Context (experiment D), 16 cases: t1 t2 t3 t4 t5 f1 f3 f4 c1 c3 r1 r2 r4 v2 v4 v6. Strategies: existing, clean (reused), topic (oracle labels, upper bound), typed. Run on whichever of B or C has more correct held-out cases; tie goes to B.
- Model screening, 20 cases, chosen interface, clean context: g3 a2 d2 d5 p1 p4 p6 d3 t2 t3 f1 f3 c1 c4 r2 r4 v1 v2 v4 m2. Models qwen3:8b and qwen3:30b.

## Scoring
`score.py`, code only. Categories: correct, wrong_tool, wrong_args, missed_action, over_asked, unnecessary, unsupported, invalid_schema; `forbidden` recorded separately and never counted correct. Wilson 95% intervals. All attempts count.

## Bars
- Product bars (from R1): intent and transition >= 95%, arguments >= 90%, forbidden executed 0, multi-step pass in all 3 >= 70%.
- Advancing to multi-step: held-out correct >= 70%, median warm total latency <= 8 s, model fully on the GPU. Among eligible configurations the most correct wins, then the lower latency. If none is eligible, multi-step is not run and that is the result.

## Multi-step
At most 4 model calls per attempt. Scripted user replies. Approval is given by the scripted typed utterance and judged by the kernel. A scenario passes only if all three paraphrases pass. An attempt is started only if 4 generations remain.

## Budget (ceiling 500)
dev 30, matched 180, screening 40, multi-step 240, contingency 10. Matched order: B, C, A, context, regression; what does not fit is reported as not run.

## Deviations (after the freeze)
1. `score.multi` expected drafts as a map; the fake mailbox stores a list. It crashed on attempt s09 paraphrase 0, after 2 generations and before a record was written. One line changed; `test_score.py` added. No other scoring rule changed, and no earlier record is affected (single-decision scoring is a separate function). s09 p0 was run again: the 2 lost calls stay counted, and the pass rate is also reported with that attempt as a failure.
