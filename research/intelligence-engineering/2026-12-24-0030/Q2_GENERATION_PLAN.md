# Q2 plan for the 16 remaining generations (NOT spent; ledger 709)

Rule: only exposed development items; results are labelled regression/development, never unseen. One GPU job at a time. Order matters: run groups A, then B, then C; stop on a confident-wrong in A or B.
Code under test: the Q2 commit (identity_extremum, entity coverage by total line, date-difference derivation) on top of b121124.

| # | items (gens) | why | outcome that would change the decision |
|---|---|---|---|
| A1 | DX03 (1) | b121124 refuses its old label-only plan; identity_extremum restores it. Direct regression check of the one replay-found regression | strict_correct -> keep; fallback/false refusal -> inspect new planner shape, revert nothing blindly |
| A2 | AU02 (1) | entity coverage by total line: expected status complete with no garbled note | still partial -> read the new requirements list from the trace |
| A3 | MX05 (1) | must not be confident-wrong; today it refuses and falls to text | confident wrong -> stop; correct via text -> record, no claim |
| A4 | TV04 (1) | version-role/figure format fix not covered by a full regression | false refusal or reversed direction -> role check needs work |
| A5 | MX10 (2) | completeness over-reach is the only cause of partial; one run decides nothing, two same-seed runs tell whether it flips | partial twice -> approve an offline completeness replay study (4.5) |
| B1 | MP10 (2) | flipped across runs (correct, refused, partial); touches derivation module edited here | any non-correct -> inspect derivation record |
| B2 | MT10 (2) with its conversation context | not evaluable in the targeted check; kernel path + LaTeX fix | still false refusal -> conversation binding issue |
| C1 | DX01, NC02, NC04 (3) | previously strict items on the table path edited here; guard against silent regression | any loss -> revert/limit the change that touched it |
| C2 | reserve (3) | TV10 once the 4.4 route change exists (2) and 1 spare | no TV10 route change -> keep the reserve unspent |
Total 16 (A 6, B 4, C 3+3). Items not run: MP04 (model arithmetic), MP09 (needs mixed prose+table operand), LD03 (ingestion caption), MT06 (kernel unit scale), PI06 (correct behaviour). None of these has a deterministic change to test.
