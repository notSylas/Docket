# Level C protocol: exposed development cases through the real application (fixed before the run)

Not unseen accuracy. The 130 qualification cases are development cases. Results are never combined with Level A/B/D numbers.

Subset (fixed now, selection by script, seed 20261224):
- Mandatory (11): the five confident-wrong items (AM02, MT06, MT07, MX05, NC09) and the six injection controls (PI01-PI06).
- Stratified random: from the remaining answerable items, 3 per answerable category (9 categories, seeded `random.Random(20261224)` over the sorted ids; for Multi-turn choose whole conversations until 3 graded turns are covered); no peeking at any outcome.
- Multi-turn conversations are run in full, in order.
- Expected size 38-45 questions, about 55-65 generations. Budget cap: ledger 364 + 62 = 424 absolute. If the cap stops the run, report the coverage achieved.

Baseline for comparison: the recorded frozen-build (6069c27) results for the same items (graded.jsonl); no baseline generations are spent.

Candidate build: `git archive` of branch recovery/intelligence-2026-12-24 at its current HEAD, exported read-only, with ONE profile change versus the branch defaults: table_recovery ON (as recommended by the table-path report). Native Docling chunking OFF; Obscura/computer control OFF; validator retry flag OFF. Diagnostic trace ON (opt-in, no excerpts) so evidence recall is measurable; its overhead is noted. Ingestion: fresh disposable library from the same 49 corpus files through the candidate's production ingestion.

Grading: the same strict criteria as PROTOCOL.md using the key (now development material). Report: strict / partial / false refusal / wrong / confident wrong / control results, correct-value rate, citation acceptance (no citation-audit downgrade), evidence recall from traces, semantic-plan correctness where trace allows, latency median and p95, generations per question, with exact denominators, side by side with the frozen results on the identical items. No extrapolation to the 100.
