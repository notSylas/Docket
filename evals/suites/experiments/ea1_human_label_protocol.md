# Human label protocol for the 80-item sheet (parallel to E-A1)

Status: **0 of 80 rows are labelled.** Nothing in E-A1 depends on these labels, and no result is called human-verified until they exist. No label in this repository or in any E-A1 output was produced by a person unless a file says so; model suggestions, if ever added, must sit in a separate `suggested_*` column marked UNVERIFIED and hidden from the reviewer until they have decided.

## Assessment of the existing sheet (`~/docket-eval-results-2026-11-10/labels/`, outside Git)

| Property | Finding |
| --- | --- |
| Independently reviewable | Yes. Each row carries question, system answer, the full cited passages (average about 1,400 characters of passages per row; for answers that cite nothing the top retrieved passages are shown and marked "retrieved, not cited"), and gold facts/quotes where they exist (64 of 80 rows). The key (`labels_key.jsonl`) is a separate file and must stay hidden from the reviewer. |
| Composition | 80 rows: 68 real system outputs and 12 deliberately seeded errors (a check on reviewer attentiveness). Strata: pass 19, fail 18, abstain 15, seeded 12, absence-uncited 11, cited-absence 5. 64 answerable, 16 not answerable. 74 answers by qwen3:14b. Mostly CUAD contracts and the Docket design documents. |
| Limits | One yes/no `correct` column only. It cannot separate wrong answer from unsupported citation from missing fact, cannot record contradictions, and has no reviewer-uncertainty field. 15 abstain rows and 16 unanswerable rows give few cases for abstention analysis. The design documents were written by the project owner; per the sheet's own rule, if the owner wrote the gold facts, someone else should label those rows. Two reviewers are needed to measure disagreement; the existing scoring (`docket eval calibrate sheet-score`) expects one label column. |
| Judge calibration need | Acceptance rule in `eval/calibration.py`: at least 30 distinct judge-scored items, both classes present, Cohen's kappa at least 0.7 between the human and the judge. 80 rows satisfy the count if at least 30 are decided. |

## Protocol (extended columns; the original `correct` column is kept for import)

Reviewer works only from the passages on the sheet, alone, without the system or the key. For every row, fill:

| Column | Allowed values | Meaning |
| --- | --- | --- |
| `correct` | yes / no / blank | Original rule: right facts, no contradiction, every claim supported. Blank only if undecidable; explain in `notes`. |
| `answerable_check` | yes / no / unsure | Do the shown passages actually contain the answer? (Catches wrong gold, and rows where the right passage was never retrieved.) |
| `supporting_evidence_ids` | citation tags, comma-separated | Which shown passages support the answer. For unanswerable rows leave empty. |
| `citation_support` | all_supported / partly / none / no_citations | Does each cited passage support the claim it is attached to? |
| `missing_facts` | free text | Required facts the answer omits (use gold facts as a hint, not as truth). |
| `unsupported_claims` | free text | Quote claims the passages do not support. |
| `contradiction` | none / answer_vs_passage / between_passages / unsure | A contradiction inside the evidence is a finding, not an error by the reviewer. |
| `abstention` | n/a / appropriate / wrongful / should_have_declined | Only for rows where the system declined or should have. |
| `confidence` | high / medium / low | Reviewer certainty. Low-confidence rows are not discarded; they are reported separately. |
| `notes` | free text | Why undecidable, ambiguities, suspected seeded error. |

Rules: do not use outside knowledge; do not look at the system's judge verdicts; one decision per row, no revisiting after seeing statistics.

## Disagreement and uncertainty

1. At least 30 rows (stratified by `stratum`, key not shown) are labelled by a **second independent reviewer**. Report Cohen's kappa between the two humans (`eval.stats.cohen_kappa`) before comparing either to any model judge.
2. Disagreements are resolved by discussion only after both sheets are locked; both original labels are kept in the record and the resolved label is a third column.
3. Rows marked `confidence: low` or left blank are excluded from kappa and reported as a count; they are not counted as agreement.
4. Seeded errors the reviewer accepts as correct are reported as a reviewer-miss rate.

## Reviewer workload

About 80 rows at 1 to 2 minutes each: 1.5 to 3 hours for the first reviewer; the second reviewer's 30 rows about an hour. Completion should not block E-A1; label work proceeds in parallel.

## Use after labelling

`docket eval calibrate sheet-score --labels <filled sheet> --key labels_key.jsonl` for judge kappa (existing). The extended columns feed the claim-level analysis (G3) and the abstention analysis; none of that is built yet.
