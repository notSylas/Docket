# Retrieval recall replay (WP-1) - development figures

Replay of the production query path with **no generation** over a read-only copy of the qualification library
(`runs/20261223-180907/data`), same recorded settings (`top_k` 12, `pool_k` 30), same authorized document scope as
the qualification, real embeddings, `generate` stubbed to return an empty string. Ledger stayed at 364 lines; a generation guard (cap 0, scratch log)
was active and was never tripped by the final runs. These are **development** cases; nothing here is an unseen accuracy figure.
Question text and expected answers are not in these files (ids, categories, chunk ids and counts only).

Files: `retrieval_replay.py` (harness), `aggregate.py`, `case_traces.py` + `frozen_audit.py`, `per_case.json` (130 cases), `summary.json`, `case_traces.json`.

## Denominators
- 100 answerable cases; **98 replayable**. MT03 and MT10 are not: the kernel issued no `documents.ask` for those turns, so no retrieval happened to replay.
- The other 8 multi-turn turns were replayed with the standalone question the kernel actually sent (recorded in the raw response); the model rewrite itself was not re-run.
- 4 cases were classified to the AGENT path (NC07, NC09, NC12, NC14). The agent chooses its own searches with the model, so it cannot be replayed without generation; their FAST retrieval (what the agent starts from) is reported.
- The 30 controls were replayed too, for the authorization check only (no recall defined).
- Required evidence = key `required_operands` (397 operands over the 98 cases), located as chunks of the required document (sentence match, or row label plus printed value). All 397 were located in the library.

## Recall at production top-k (98 cases)
| Measure | Result |
|---|---|
| Required document recall, in authorized scope (all required docs retrieved) | 97/98 (99.0%) |
| Required evidence recall, all operands retrieved at any production stage (text search or table search) | **95/98 (96.9%)** |
| Same, operand level | 364/397 (91.7%) |
| Required evidence in the text search stage only (cases whose route ran text search: 59) | 58/59 |
| Required evidence reaching the model prompt (text-search cases) | 58/59 |
| Required table offered to the planner (table-route cases) | 43/43 (100.0%) tables; all required tables offered in 42/42 table-route cases that need one |
| Offline diagnostic, NO authorized scope (whole 49-document library, same top-k): all operands | 88/98 (89.8%) |
| Offline diagnostic, no scope: required document recall | 97/98 (99.0%) |
| Mean document precision of the retrieved top-k | 0.9383 |
| Mean chunk precision of the retrieved top-k (required chunks / retrieved) | 0.2833 |
| Cases with an in-scope distractor document | 13 (mean 4.7 distractor chunks in top-k; rank-1 is a distractor in 3; a distractor chunk reaches the prompt in 13) |
| Mean rank of best required chunk | 1.5773 |

Misses at any stage (3 cases): MX08 (5/8 operands, 0/2 tables offered), NC15 (12/40, a 126-chunk cell-per-chunk CSV; 40-row aggregation), MP01 (0/2; identity route, no retrieval ran).
Unscoped misses (10 cases) are mostly multi-document or aggregate questions; the scope hides most of them in the qualification setting.

### By category (all operands retrieved at any stage / reaching the prompt / unscoped diagnostic)
| Category | Cases | Any stage | In prompt | Unscoped |
|---|---|---|---|---|
| DOCX table reasoning | 10 | 10/10 | 6/10 | 10/10 |
| Direct factual retrieval | 10 | 10/10 | 9/10 | 10/10 |
| Long-document and hierarchical retrieval | 10 | 10/10 | 7/10 | 10/10 |
| Mixed table-and-prose reasoning | 10 | 9/10 | 7/10 | 9/10 |
| Multi-table and cross-document reasoning | 10 | 9/10 | 8/10 | 7/10 |
| Multi-turn conversational reasoning | 8 | 8/8 | 5/8 | 7/8 |
| Numerical calculations and aggregation | 15 | 14/15 | 3/15 | 13/15 |
| PDF table reasoning | 15 | 15/15 | 5/15 | 14/15 |
| Temporal and version-aware reasoning | 10 | 10/10 | 9/10 | 8/10 |
"In prompt" is meaningful only where the text path ran; table-route questions never build a prompt from retrieved chunks, so they count as not-in-prompt.

## What this says about the independent taxonomy (development reading, not a verdict)
Of 98 replayable cases, retrieval had put all required evidence in front of the pipeline in 95. Among the 41 false refusals, 34 partial, 17 strict-correct and 6 wrong answers,
required evidence was retrieved in 39/41, 33/34, 17/17 and 6/6. So retrieval recall is not the binding constraint for the measured 17%;
the downstream stages are (planning, table selection and operation, citation and numeric validation, answer shape). Table-route retrieval offered the required table in every table-route case that needs one,
yet most of those ended in refusal, which locates those failures in plan construction and validation, not in finding the table.
This matches the independent attribution only partly: the 15 "Evidence selection" items include cases where the right table was offered and a different one chosen (selection within the offered set, not retrieval).

## Replay fidelity
Re-running the FROZEN build's citation audit (read-only source tree) on the recorded answers and recorded citations, with the replayed prompt passages, reproduces the recorded
violation codes in **64/64** text-route and **54/56** table-route answers (120 answers that cited something).
The two table-route differences are expected: production audits those with the engine's operand record, which the response does not carry.
The working tree's audit differs from the recorded codes in many cases because WP-2 changes are in flight there; the case studies label which tree each statement comes from.

## Eight end-to-end case studies (`case_traces.json`)
Chosen across mechanisms of the independent taxonomy. Each has the recorded response, the replayed retrieval and selection, and the audit re-run with the diagnostic trace on.
| Case | Mechanism (independent) | Recorded grade | Operands retrieved | Route | Frozen audit replay codes |
|---|---|---|---|---|---|
| DF01 | Citation grounding (right value, downgraded to partial) | partial | 1/1 retrieved, 1/1 in prompt | text | ['citation_irrelevant'] |
| MP01 | Evidence selection (required evidence not retrieved; false refusal) | false_refusal | 0/2 retrieved, 2/2 in prompt | identity | [] |
| PT02 | Semantic planning (plan rejected; false refusal) | false_refusal | 1/1 retrieved, 0/1 in prompt | table | [] |
| NC03 | Unsupported execution shape (false refusal) | false_refusal | 2/2 retrieved, 0/2 in prompt | table | [] |
| PT07 | Document extraction (partial) | partial | 1/1 retrieved, 0/1 in prompt | table | [] |
| NC09 | Unit compatibility, confident wrong | wrong | 5/5 retrieved, 0/5 in prompt | table | ['citation_irrelevant', 'numeric_unsupported'] |
| AM02 | Entity resolution / ambiguity, confident wrong on a control | failed_control | (control) | text | [] |
| PT04 | Answer synthesis (partial) | partial | 1/1 retrieved, 1/1 in prompt | multi_document | ['citation_irrelevant', 'numeric_unsupported'] |

DF01 is the clearest causal chain: the right chunk is rank 1, cited, and contains the value; the answer is downgraded only because the entity check looks for the company name in the cited chunk's text and the name sits in another chunk (a citation false negative, `citation_irrelevant`).
Stages that need a generation (the planner's proposal, the answer text) come from the recorded raw response, not from replay.

## Not computable, and why
- Retrieval for MT03 and MT10 (no `documents.ask` issued).
- Agent-path questions' own searches (NC07, NC09, NC12, NC14): need the model.
- Planner proposals and answer text: recorded only; the stubbed planner returns nothing, so replayed table-route cases end in a refusal at the plan step (retrieval and offered tables are unaffected, as they come before it).
- Replayed model rewrite for follow-ups: the kernel's recorded standalone question was used instead.
- Per-leg (FTS vs vector) attribution is in the trace (`retrieval.legs`); it is not summarized here because the bulk traces were kept out of the repository.
