# Human review handoff, concise (parallel workstream; not part of the E-A4 decision)

**Status: 0 of 20 pilot cases and 0 of 80 sheet items are human-labelled.** Nothing in the E-A4 design, the manifest or any report may be described as human-validated. E-A4 measures retrieval of CUAD-annotated evidence; it makes no claim about answer correctness.

## What to hand the reviewer
- Pilot (20 cases): `~/docket-ea2/human-pilot/reviewer_packet.md` and `pilot_sheet.csv` (or `.jsonl`). Unchanged since creation; checksums in `~/docket-ea3/pilot-packet.sha256`.
- Full sheet (80 items): `~/docket-eval-results-2026-11-10/labels/label_sheet.csv` with `LABELING_INSTRUCTIONS.txt`. The pilot's 20 cases are a subset (same item ids).
- **Never hand over:** `pilot_selection_key.json`, `labels_key.jsonl` (they reveal strata, seeded errors and judge verdicts).
- Rules (also at the top of the packet): judge only from the shown passages; work alone; no model scores; decide each case once; blank `correct` plus `confidence: low` when undecidable; disclose if you wrote the question or the documents.

## How a submission is checked (read-only; fills nothing)
```sh
python evals/suites/experiments/ea3_label_intake.py --sheet <returned.csv> --original ~/docket-ea2/human-pilot/pilot_sheet.csv
python evals/suites/experiments/ea3_label_intake.py --sheet <returned80.csv> --original ~/docket-eval-results-2026-11-10/labels/label_sheet.csv
```
It refuses a sheet whose items or order differ, flags edited fixed columns and out-of-vocabulary values, and prints `human-labelled: N/total`. Only `complete` rows count; blank, partial and low-confidence rows are reported separately.

## Adjudication plan
1. Reviewer 1 labels the 20 pilot cases, then the rest of the 80. Reviewer 2 independently labels at least 30 of the 80 (including the pilot's stratified spread) without seeing reviewer 1.
2. Human-to-human agreement first: Cohen's kappa (`docket.eval.stats.cohen_kappa`) on rows both completed with confidence not low; report the count excluded.
3. Disagreements are resolved by a recorded discussion between the two reviewers, blind to any model verdict. Both original labels stay in the record; the resolved label goes in a separate `adjudicated` column. Unresolved rows stay unresolved and are counted.
4. Only after step 2 is any model judge compared to the human labels (`docket eval calibrate sheet-score`; acceptance needs at least 30 distinct items with both classes and kappa at least 0.7).
5. Seeded-error rows that a reviewer accepts as correct are reported as a reviewer-miss rate, not hidden.

## What this does not do
No model-suggested label, no auto-fill, no inference from the pilot to the 80, and no use of these labels to tune KAG-lite or any retrieval setting.
