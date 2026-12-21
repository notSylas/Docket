# 44 - DIR-01: bottom-up candidate construction + discriminative ranking (experiment report)

**Verdict: REVISE (do not adopt, do not discard).** The mechanism is safe and fast but, as built (lexical ranking only), it does not raise accuracy over the existing planner path. It removes the model call and the confident wrong answers it was tested on, at the price of more refusals. All grades are AI-prepared and provisional (not human-validated). 16 dev + 14 held-out questions over a 7-document scratch library (the earlier 25-document recorded runs are not reproduced one for one). This is nowhere near a 95% claim; the 95%/zero-error requirements are untested here.

## What was built (opt-in, default off)
`services/tables/candidates.py` (flag `DOCKET_CANDIDATE_ENGINE_ENABLED`, wired into `QueryService._ask_table`; the old `TableQuery` is unchanged when off). Zero model calls. Pipeline: constraint extraction (entities, periods, thresholds, operation cues) -> hierarchical linking (table -> column header parts -> cell values, incl. typed rules: 0/1 columns, numeric ranges) -> typed program enumeration over the existing Plan types -> hard constraints (authorization, unique column names, numeric targets, row uniqueness, unbound entities/periods, unit match) -> lexical IDF ranking with margin/min-score selection -> existing `TableEngine.execute` + `render` (provenance unchanged). Ambiguous or unresolved requests become a limitation; no other entity is ever substituted. Reproduce: `evals/dir01/run_experiment.py` (modes `oracle`, `replay`, `live`), `summarize.py`; results in `evals/dir01/results/*.jsonl`, summary in `results/summary.txt`; tests `backend/tests/unit/test_candidates.py` (26, incl. 8 counterfactuals) + 163 passing with the affected table/unified suites.

## Design of the test
Dev set frozen before any candidate output (`cases.json`, sha in `build_cases.py`): 8 failures (5 with recorded failure traces, 3 unrecorded), 4 controls, 4 adversarial (absent entity, similar-but-absent measure, ambiguous period, unauthorized scope). Held-out set (10 answerable + 4 adversarial) written after the first replay and the revisions below, before any run on it, never tuned on. **Post-freeze revisions made on dev evidence (disclosed):** R1 a date followed by "release/report/..." is a document reference, not a data period; R2 "Table N" pins and prefers the table captioned N; R3 penalty for unmentioned parent-section words; R4 a period every measure column states cannot distinguish sides.

## Results
| Metric | Result |
|---|---|
| Oracle program feasibility (existing engine, dev answerable) | 8/12; not feasible: d22 (every month column has the same stored name), d23 (count across columns: no such operation), d21 (engine refuses row as badly read), d02 (engine refuses a blank embark_town) |
| Candidate recall@32 (feasible dev) | 7/8 (unbounded 7/8; pruning loss 0) |
| Top-1 semantic plan / exact execution (feasible dev) | 5/8 / 5/8 |
| Replay strict, dev / held-out | 5/12 / 6/10 |
| Live strict, existing path / candidate (22 answerable) | 12/22 (55%) / 11/22 (50%) |
| False refusals, existing / candidate | 8 / 10 |
| Confident incorrect | existing 2 (d18 wrong figures from text, d10 reversed sign); candidate 1 (d18: routed to the text path, the candidate engine never ran) |
| Adversarial safe refusals (8) | 8/8 both; authorization violations 0 both |
| Generative calls (30 live questions) | 34 existing / 5 candidate (all 5 on questions the router sent to the text path) |
| Median latency | candidate engine: generate 0.07 s, rank 0.003 s, end-to-end 0.27 s; live table-route 0.44 s vs 1.76 s existing |
| Provenance | every answered candidate result carries the engine's operand citations, same as before |

## Causes of the candidate's misses (separated)
- **Knowledge representation:** d22 identical column names; d20 Table 2 stored without its caption (cannot tell level from change); h09 header years not propagated (only "Oct. 2023" carries a year, so "December 2023" cannot bind).
- **Operation coverage:** d23 (count across columns), argmin/argmax with label (not built).
- **Ranking/semantics (lexical limit):** d26 "PCE" cannot bind "Personal consumption expenditures" (abbreviation) and "percent change" fires a difference cue; d15 "Total" vs "Other" measure column lost by 0.04 under the margin; h02 correct program scored 4.73 under the fixed 5.0 floor.
- **Candidate construction/cue bug:** h06 "How many more ... than" matched the count cue so no pair program was built (a one-line cue fix, deliberately not applied after seeing held-out results).
- **Engine strictness (not the candidate engine):** d21, d02.
- **Routing:** d18 and h10 never reach the table path, so neither arm's table logic matters there.
Retrieval and pruning were not the cause (recall 7/8, no pruning loss).

## Conclusion and next step
Hypothesis half-supported: building and checking programs removes invented identifiers and wrong-entity answers (0 confident incorrect from the engine, 8/8 adversarial) and cuts latency ~4x with no model call, but a lexical discriminator is too weak to match the planner's recall on abbreviations, synonyms and caption-less tables. Recommended revision (one change at a time, each against a fresh set): add a semantic ranker over the bounded candidate set (the existing embedding component, scoring candidate verbalizations; no new dependency) and fix the representation gaps above, then use the planner only as a fallback proposer whose output must be one of the constructed candidates. Keep disabled by default; independent review required before enabling.

---

## Correction added 2026-12-06 (original text above is unchanged)

**d22 was wrongly declared inexpressible.** The row "Oracle program feasibility … 8/12; not feasible: d22 (every month column has the same stored name) …" and the representation bullet "d22 identical column names" are wrong. The stored column names are unique (`2024 / May r / Billions of chained (2017) dollars, seasonally adjusted at annual rates`); I judged from a truncated print and never executed the oracle. The oracle does execute (value 2.3, one operand). Correct figures: oracle feasibility **9/12** on the DIR-01 dev set, and d22's DIR-01 failure was a ranking/construction failure (price-base years read as period filters), not a representation limit. Frozen record: `evals/dir01/results/audit_findings.json` (F1) and the corrected case `evals/dir01/cases_v2.json`. The recorded DIR-01 results (`dev_*`, `heldout_*`) are unchanged and still reflect the original run. Other corrections F2-F9 are in the same findings file. The author of DIR-01 and of this correction is the same model; this is AI review, not independent or human verification.
