# 40 - Correctness closeout and adaptive inference qualification

Code `3e0a44b` (after `ff72875`). Docs 37-39 unchanged. Data: `local-archive/accuracy-diagnosis-2026-12-04/closeout/` (eligibility rules written before any thinking-off run, driver, `routes.jsonl`, `live.jsonl`, `pilot.jsonl`). Library: scratch copy of the 10-document corpus. **Generation calls used: 15 of 16** (q20, q22, q30 live: 5; thinking-off pilot: 10, two questions made a second citation call). All grades AI-assisted and provisional. One sample per question.

## Part 1 - Correctness closeout

**Live re-checks (not a full rerun).**
| Question | Result | Calls | Time |
|---|---|---|---|
| q20 | correct: -0.1, deterministic, cited to the table cell; the guessed filter 0.4 was dropped and recorded | 1 | 4.8 s |
| q22 | both documents resolved, both figures correct (3.7% December, 3.9% February), cited to the right passages. **One extra sentence is unsupported:** it quotes "labor market conditions remained strong in recent months", which is not in the cited chunk | 2 | 32.4 s |
| q30 (route changed to table) | correct abstention, no citations; the planner returned "no operation" and the question fell to text | 2 | 11.3 s |

**Routing question (q09, q26, q30).** Re-planned all 30 questions with their real scopes and a stub generator (0 calls): 28/30 routes equal the live run. q09 and q26 match, so the earlier reported changes came from comparing without scopes. The differences are q22 (intended: now multi-document) and q30 (text to table, because "January 2024" plus "BEA release" now resolves to the BEA document; it still abstains).

**q20 filter removal can discard a real constraint (found, fixed in `3e0a44b`).** `ff72875` dropped any ungrounded filter on an output column, including comparison filters and amounts spelled in words ("more than five hundred thousand" planned as `gt 500000`). It now drops only an `eq` filter in a single-row lookup, and never when the question contains comparator wording or a spelled-out amount. Deterministic: tests for each case pass (174 in the affected files); the recorded q20 plan still normalizes and no other recorded plan in the 30 changes. Residual limit: a guessed value that happens to occur in the question is treated as grounded.

**Still blocked (probes run through the real chain on the fresh library at `71824bb`, and the validator unit tests re-run at `3e0a44b`; the probe script itself was not re-run after `3e0a44b`):** invented filter values, unmet thresholds and wrong directions, ambiguous rows, damaged table, table outside the authorized scope, requests to compute percent change or median. No authorization violation in any run (citations only from the question's documents; q26 and q30 cite nothing).

**Factual correctness and strict citation-supported correctness, reported separately (rubric unchanged).**
| | Count |
|---|---|
| Factually correct, answerable (live run 22, plus q20 and q22 from the re-check) | **24/24**, from two separate runs, not one pass |
| Citation-supported by the mechanical check | 21/24: q02, q13, q14 fail it |
| Citation-supported after review | 23/24: q13 and q14 cite the answer cell, the key cell and the header cells, which does support the value (the check wants a whole row in one chunk); **q02 does not**: the live answer cited the "30 days" clause, not the 60-day passage, and Docket flagged it |
| Clean of unsupported added statements | 23/24: q22 has the unsupported sentence above |
| Correct abstentions | 6/6 |

So the 23/24 target is met on factual correctness, but strict correctness with citations is not clean for q02 and q22. These are model-text issues (wrong chunk cited, an added quotation), not table or routing issues; the deterministic table answers are cited from execution output.

## Part 2 - Thinking-off pilot (candidate only)

Rules fixed beforehand (`ELIGIBILITY_RULES.md`): one resolved document, route identity or text, evidence present, single fact, no condition/exception/negation, no comparison, no numerical reasoning; never question length. Eight questions: q01 and q02 (conditional/exception controls, ineligible by rule 4), q03, q04, q05, q07, q09, q12 (eligible). Same retrieval, same prompt, T 0.6, only `answer_think` off.

| Q | Eligible | Facts (on / off) | Cited support (on / off) | Time on / off |
|---|---|---|---|---|
| q01 | no (unless) | ok / ok | yes / yes | 10.5 / 6.9 s |
| q02 | no (if...not) | ok / ok | no / **yes** | 17.2 / 5.2 s |
| q03 | yes | ok / ok | yes / yes | 14.2 / 4.0 |
| q04 | yes | ok / ok | yes / yes | 13.4 / 5.8 |
| q05 | yes | ok / ok | yes / yes | 10.9 / 5.0 |
| q07 | yes | ok / ok | not whole-passage / same | 9.2 / 2.4 |
| q09 | yes | ok / ok | yes / yes | 8.6 / 2.4 |
| q12 | yes | ok / ok | yes / yes | 8.7 / 3.4 |

Result: no regression in factual correctness, completeness, citation support or false refusals on any of the eight, including both exception-bearing controls. Median 10.7 s to 4.5 s over all eight; 10.1 s to 3.7 s over the six eligible ones (these include time from a second citation call in two cases). The earlier measurement (doc 28: 10/12 against 11/12 with thinking off, losing completeness on exception clauses) is not contradicted: the exception-bearing clauses were kept outside the eligible set on purpose, and eight questions cannot show a rare loss. **Verdict: passes the pilot; qualifies the route as a candidate for fresh evaluation only. Not enabled; no default changed; the rules are not implemented in code.**

## Part 3 - Recommended unified candidate

One resident qwen3:14b, num_ctx 8192, T 0.6, thinking on by default, with the recovery already in the code: unified engine, structured evidence, deterministic table execution and the numeric contract, role-based plan validation, table structure repair, explicit source resolution with date and identifier references, multi-document retrieval, front matter for title questions. Coverage guard, claim verification and model switching stay off. `keep_alive` long. No new flag is proposed; the thinking-off route would need one switch if it is later qualified.

## Remaining release blockers
1. No full pass has been run on the final code (24/24 comes from two runs). A fresh independent question set is required; the 30 are development data, and 95% cannot be claimed from them.
2. q22 added an unsupported quotation and q02 cited the wrong passage: citation support of model-written text needs a decision (verification of added claims is off).
3. Simple-question latency: deterministic table answers take 1.2-4.8 s, but prose answers with thinking on take about 10 s against the 5 s goal. Thinking-off is the only measured route to it and needs a fresh evaluation of the eligible class.
4. The thinking-off pilot is eight questions. Eligibility rules are not implemented or tested in code.
5. Generation calls per question are still not logged; they were counted here only by a wrapper.
6. Full backend test suite not run (only directly affected suites).
