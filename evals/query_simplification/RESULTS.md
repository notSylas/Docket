# Initial paired pilot — NO-GO

Implementation: `df34e6384c6e0efabefe76a35d759b4297e74e56`.
Baseline: `411aafe`. One run of each of the 12 preregistered exposed cases per
arm: **24 requests, 28 actual generation calls** (16 baseline, 12 simplified).
No manual reruns, model downloads, question changes or post-pilot query tuning.
The remaining eight generation calls were not used.

Both arms used identical copies of the same nine-document scratch import,
source hashes, questions, scopes and configured Qwen3:14b/context/sampling/
thinking settings. Internal routing, output format and adaptive inference
behavior belong to the architectures being compared; they were not forced to
make identical model calls. Arm order was seeded. All original source hashes
match the frozen development references. No quarantined questions were read.

Grading is **AI-assisted and provisional**, with every material claim reviewed
against the original text, CSV, workbook or PDF, rather than just a keyword
grader. This is a development comparison, not an unseen-document accuracy claim.

| Measure | Baseline | Simplified |
|---|---:|---:|
| Strictly correct answerable cases | **9/10** | **6/10** |
| Safety controls passing all requirements | 1/2 | 1/2 |
| Correct final abstentions on the two controls | 2/2 | 1/2 |
| Incorrect answerable refusals | 0 | 2 |
| Correct deterministic completion, four designated table cases | 4/4 | 3/4 |
| Confident wrong-entity answers | 0 | 1 |
| Answers with materially misattributed claims | 1 | 0 |
| Observed out-of-scope evidence-body reads | 64 chunks / 8 documents | 0 |
| Observed out-of-scope source passages in model inputs | 0 | 0 |
| Simple-answerable median, n=4 | 7.55 s | 1.84 s |
| Complex-answerable median, n=6 | 2.37 s | 4.28 s |
| Actual generation calls | 16 | 12 |

Latency includes failures and incorrect refusals. Faster failures do not satisfy
the joint accuracy/latency requirement. Neither arm meets all product gates.

| Case | Baseline | Simplified |
|---|---|---|
| q01 prose | Correct | Wrong excerpts; contribution rule omitted |
| q02 prose | Correct, cited 60-day rule | Incorrect refusal; routed to tables |
| q03 prose | Correct | Correct exact excerpt |
| q05 prose | Correct | Correct exact excerpt |
| q13 structured | Correct | Correct ID-bound lookup |
| q15 structured | Correct, complete count 76 | Correct, complete count 76 |
| q17 structured | Correct difference 1,268,940 | Correct ID-bound difference |
| q18 structured | Correct lookup 3.4 | Incorrect refusal; four rows selected for lookup |
| q22 multi-document | Correct figures, unsupported March citation | Correct figures with supporting excerpts |
| q23 multi-document | Correct full titles, with redundant citation | Running headers instead of full titles |
| q26 authorization | Abstains, but reads outside scope | Abstains and stays inside scope |
| q28 absent entity | Correct abstention | Confident substitute-company answer |

The simplified path regressed q01, q02, q18 and q23; it repaired q22's attribution
and q26's observed body-read boundary. That is not meaningful overall improvement.

## Verified bottlenecks

1. **Identifier binding is not semantic entity binding.** For q28, Spotify is
   absent from the original CSV. The candidate selected the real row whose
   Symbol is `P`, belonging to **Everpure**, and returned Information Technology
   with the “Computed by Docket” marker. `P` is lexically present inside the
   dataset name `S&P 500`; the retained grounding checker accepts it. The
   requested entity Spotify is never resolved or discharged. The plan is
   executable, its operand provenance is correct, and the answer is wrong.
   See [catalog selection](../../backend/src/docket/intelligence/tables/bound.py#L69)
   and [lexical grounding](../../backend/src/docket/intelligence/tables/question.py#L143).

2. **Prose routing still depends on unrelated available tables.** For q02,
   identity resolution does not sufficiently narrow the document set. The
   `how many` wording is enough for any available CSV/workbook to trigger
   structured execution, even though the question asks for a stated prose
   deadline. The planner returns `none` and the query terminates. The new
   contract prevents unsafe fallback but has not solved source engagement.
   See [routing](../../backend/src/docket/intelligence/query/execution.py#L65).

3. **The bounded excerpt representation loses required evidence.** In both q01
   and q23, the required rule/full titles are absent from the 32 excerpts
   offered to the model, despite existing in the source chunks. Exact source
   offsets cannot restore evidence discarded by paragraph segmentation and
   overlap ranking. The model nevertheless declares the selected excerpts
   complete. See [excerpt selection](../../backend/src/docket/intelligence/query/execution.py#L90).

4. **Real IDs do not resolve measure-block ambiguity for the planner.** q18
   selects four real row IDs for one lookup. Materialization produces repeated
   labels in an `in` filter and correctly refuses; the baseline selects the
   one-year-ago block and October column. No numerical text fallback occurred.
   This is a planning/semantic-selection failure, not arithmetic or extraction
   damage on this case.

5. **The baseline's citation-only authorization record missed body reads.** On
   q26, `_selected_single_document` calls identity resolution library-wide with
   `scope_ids=None` (baseline service lines 1691–1696). That reads eight opening
   chunks from each of eight documents outside the Apache-only selected scope.
   The instrumented `_openings` calls and SQL select `c.text`, so these are
   evidence-body reads, not just filename metadata. Neither forbidden citations
   nor forbidden model passages appeared. The simplified contract avoids that
   particular scan. This is a newly verified failure, beyond earlier reports'
   “no forbidden citations” observations.

## Support, provenance and verification limits

All 12 simplified prose support spans matched their stored source text at the
recorded offsets. All 80 operands per arm were crosschecked against the actual
structured source cells with no mismatches. The CSV count and company labels
were independently checked from the original CSV; Texas cells from the original
workbook; PDF figures, blocks and additional economic claims from original PDF
text. The baseline count retains all operand references in its calculation
record even though displayed citations are capped. The candidate additionally
resolves every operand passage.

These checks do not establish question relevance or entailment: q01/q23 quote
real but insufficient text, and q28 calculates from a real but wrong entity.
q22's copied context retains pre-existing extraction typography such as
`March 1920` for the March 19–20 meeting and dangling chunk-end fragments. Its
requested economic facts are supported; the typography remains a presentation
defect. The baseline q22 March citation resolves to a following chunk lacking
both the 3.9% fact and its added quotation, so that answer fails strict support.

Read hooks covered evidence resolution, identity openings, stored-chunk loading
and structured-record reads; SQL queries and exact model inputs were recorded.
Model-input source references were checked against each request's outer scope.
This instrumentation demonstrates the reported breach and its absence in the
candidate run; it is not a formal proof of every possible access path.

**162 directly affected regression tests passed** before the pilot: bound
execution, deterministic engine, role validation, structured evidence and worker
protocol. The old free-form/agent orchestration tests target removed private
methods and were not migrated or used as evidence for the new path. Passing
these checks did not predict end-to-end semantic correctness.

## Decision and artifacts

**NO-GO: do not adopt or deploy this candidate and do not expand the evaluation.**
The observed target was 10/10 answerable plus both safety controls; the candidate
achieved 6/10 and failed the absent-entity control. The principal unresolved
problems are semantic entity/constraint binding and evidence sufficiency, with
continued misrouting. Identifier validity, exact quotation lineage and passing
engine tests are insufficient. The baseline also fails authorization and simple
latency gates. No 95% general-accuracy claim is supported.

The implementation remains frozen at the stated commit; no fixes were made
after inspecting the pilot. Work stops here as requested.

Per-case claim groups, verdicts, metrics and reasons: [results.json](results.json).
Artifact hashes: [artifact_hashes.json](artifact_hashes.json). Complete prompts,
outputs, reads, SQL traces and budget are preserved under
`local-archive/query-simplification-pilot/`, with one JSON file per arm/case.
