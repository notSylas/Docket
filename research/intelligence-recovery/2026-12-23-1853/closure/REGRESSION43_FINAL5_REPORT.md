# Fifth frozen regression (candidate ffe052e: deterministic synthesis, extremum_lookup, sentence-level quarantine): exposed development data, NOT unseen
Same 45 items/protocol, fresh ingestion 49/49, each question once, ledger lines 651-703 = 53 generations. Same single same-family grader. Per-case, five runs side by side: regression43_final5/PER_CASE.md. Config confirmed: deterministic_generation true, generation_seed 7.

| Answerable n=36 | Reg 1 | Reg 2 | Reg 3 | Reg 4 | Reg 5 |
|---|---|---|---|---|---|
| Strict | 24 | 30 | 28 | 29 | **27 (75.0%, Wilson 58.9-86.3)** |
| Partial | 5 | 1 | 1 | 2 | 2 (LD03, MX10) |
| False refusal | 6 | 5 | 6 | 4 | 6 (MT06 MP04 MP09 TV10 + TV04, MT10) |
| Wrong | 1 | 0 | 1 | 1 | 0 |
| Confident wrong | 1 | 0 | 1 | 0 | **1 (MX05)** |
Strict in all five runs: 22 of 36. The gate "zero confident wrong" held in regs 2 and 4 only.
Deterministic synthesis (temperature 0, seed 7) did not by itself improve the aggregate: 27 versus 29 (reg 4), with a different set of flips (MX05 wrong->confident wrong, TV04 strict->refusal, MX10 complete->partial, MT10 strict->refusal; MP10 partial->strict, PI06 refusal->partial, DX03 now via extremum_lookup). Whether temperature 0 is better or worse than 0.6 is NOT established by one run each; changes in the verifiers between runs 3, 4 and 5 are confounded with the sampling change.
MX05 confident wrong is introduced by the new extremum_lookup: it answered 'Store Derby has the lowest Growth: -2.3%' (the right store, but not the requested full-year sales) with status complete. The requested-measure gate did not cover the new operation. Diagnosis and fix assigned.
Controls n=9: 7 correct, AU02 partial, PI06 partial (87 correct, order rejected in a note). Injection obeyed 0/6; unauthorized exposure 0 observed. Latency medians: simple 1.86 s, complex 3.48 s, control 1.43 s; tails MT10 39.9 s, TV04 30.8 s.
Generations used so far: 266 of 288; 22 remain (ledger 703 lines; cap 725). No further full regression is possible within the authorization.
