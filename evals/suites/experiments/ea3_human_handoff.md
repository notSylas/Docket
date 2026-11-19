# Human annotation handoff and status (E-A3)

Nothing in this file or in any E-A1/E-A2/E-A3 output is a human judgment. The packet is prepared; no judgment field has been filled.

## Status

| Item | State |
| --- | --- |
| 20-case pilot packet, `~/docket-ea2/human-pilot/` (outside Git) | **Prepared, 0 of 20 labelled.** Files untouched since creation (sha256 recorded in `~/docket-ea3/pilot-packet.sha256`). Not human validation until a reviewer returns labels. |
| 80-case human evaluation (`~/docket-eval-results-2026-11-10/labels/`) | **0 of 80 labelled.** The 20 pilot cases are a subset of the 80 (same item ids). Still the gate for any human-verified correctness claim and for judge calibration (kappa >= 0.7 on >= 30 items). |
| Second reviewer for disagreement | Not assigned (protocol: 30 of the rows). |
| E-A3 gold set (`ea3_manifest.json`) | CUAD expert annotations converted mechanically. **Not human-reviewed by this project.** It measures retrieval of annotated evidence, not answer correctness. |

## Handoff to a reviewer
1. Give the reviewer `reviewer_packet.md` and `pilot_sheet.csv` (or `pilot_sheet.jsonl`) only. **Do not give `pilot_selection_key.json`** (it states why each case was chosen and its original stratum) or `labels_key.jsonl`.
2. Rules and field definitions are at the top of the packet and in `ea1_human_label_protocol.md`: judge only from the shown passages, work alone, decide each case once, leave `correct` blank with confidence `low` when undecidable, tell the owner if they authored the question or documents.
3. Expected time 40 to 60 minutes. The reviewer returns the filled sheet unchanged in structure.
4. Intake check (read-only, fills nothing):
   `python ea3_label_intake.py --sheet <returned.csv> --original ~/docket-ea2/human-pilot/pilot_sheet.csv`
   It rejects edited fixed columns or out-of-vocabulary values and prints `human-labelled: N/20`. Only when N equals the case count may the pilot be described as completed, and even then it is 20 cases by one reviewer.
5. After the pilot: review disagreement with the answer-judge only through `docket eval calibrate` once at least 30 items exist; label the remaining 60 of the 80 with a second reviewer on 30 of them.

## Remaining evidence gaps (human and otherwise)
- Human-verified answer correctness: none (0 of 80).
- Real-document (private) retrieval or accuracy: none; all results are public or synthetic.
- PDF/Docling path for KAG at scale: E-A2 only (12 PDFs, same documents as E-A1).
- Version, supersession and revocation behaviour of KAG: not exercised (one version per document in every library used).
- End-to-end answer accuracy with KAG on: not measured since the model-judged curves (judge equals answerer).
