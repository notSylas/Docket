# 26 - Claim-level grounding and verification (E4)

Status: experimental, shadow mode only, default off. Branch `feat/claim-verification` (from `feat/table-intelligence` 34441a9).
Code: `backend/src/docket/services/verification/`. Offline evaluation: `local-archive/e4-claim-verification-2026-12-02/` (git-excluded).

## What it is

After the final answer exists, split it into atomic claims (one sentence or bullet each), tie each claim to the citation tags written in its own sentence (else its paragraph, else the whole answer; the scope is recorded), and give each claim a verdict against only its own cited passages:
SUPPORTED, CONTRADICTED, INSUFFICIENT or NOT_APPLICABLE (abstentions, generated boilerplate). Answer roll-up: any CONTRADICTED = flagged; all SUPPORTED = verified; otherwise unverified; abstention = not applicable.
Each claim keeps a value provenance (extracted, normalized, inferred, computed) and a method (deterministic, semantic). Nothing here edits, suppresses or delays an answer: the record goes to `QueryResult.claim_verification` (None unless `DOCKET_CLAIM_VERIFICATION_SHADOW=true`), wrapped so any failure leaves the result untouched.
The earlier simplistic name check was not used.

## Deterministic checks (conservative)

CONTRADICTED only when explicit: a number bound to the same words with a different value (best unique context match), currency / percent-vs-absolute / scale mismatch next to a shared context word, a date with a different value for the same event, a governing-law jurisdiction different from the one the cited clause names, a party name (with legal suffix) absent from the cited text and file name while that text names other parties, a citation outside the authorized set, or a claim that names a file other than the one it cites. E3 results are recomputed in Decimal from the recorded operation and operands (sum, average, min, max, count, filter, difference, compare, lookup). Finding a claim's values in the evidence is reported as INSUFFICIENT (grounded): deterministic checks never certify prose. The only deterministic SUPPORTED are a verbatim quotation of the cited passage and a recorded calculation that recomputes to the claimed result and was verified against the page. Keyword overlap is never support.

## Semantic verifier

`SemanticVerifier` protocol: one claim plus only its cited evidence; reply `{verdict, supporting_quote, reason}`. The LLM-backed version uses the existing gateway (qwen3:14b, temperature 0, think off, JSON format), fences the evidence with a per-call random token and tells the model it is untrusted data whose instructions must be ignored. Parsing is strict (exact keys and types). A SUPPORTED or CONTRADICTED verdict is kept only if its quote occurs verbatim (whitespace and quote-style normalized) in the evidence shown; otherwise, as with malformed JSON, a gateway error or a timeout, it becomes INSUFFICIENT. The model's verdict is not trusted by itself. A semantic SUPPORTED is also refused when a deterministic check found a claimed number, date, jurisdiction or party missing from the evidence.

## Offline evaluation (read the caveats first)

Sample: 42 answers, 58 labelled claims. Real: 20 answers / 32 claims (15 recorded accuracy-phase-1 answers with their retrieved text, 5 recorded E3 table answers with their calculation records). Synthetic: 22 answers / 26 claims, mutations of those real answers (number, date, governing law, party, dropped exception, unsupported appended sentence, fabricated citation, wrong cited chunk, E3 currency / number / tampered record) plus 5 correct paraphrases. Phase-1 abstentions and E1 answers were not used (E1 recordings hold no chunk text).
Incorrect claim = label `contradicted` or `unsupported` against the cited text (4 real: 1 wrong governing law, 1 misattributed quote, 2 party names that appear only in the file name).

| Claim level | Det only (all) | Det+sem (all) | Det only real | Det+sem real | Det only synth | Det+sem synth |
|---|---|---|---|---|---|---|
| Incorrect claims | 22 | 22 | 4 | 4 | 18 | 18 |
| Flagged CONTRADICTED | 12 | 17 | 0 | 0 | 12 | 17 |
| Not certified (not SUPPORTED) | 22 | 21 | 4 | 3 | 18 | 18 |
| Missed (wrongly SUPPORTED) | 0 | 1 | 0 | 1 | 0 | 0 |
| Correct claims | 36 | 36 | 28 | 28 | 8 | 8 |
| Correct wrongly flagged (FP) | 0 | 0 | 0 | 0 | 0 | 0 |
| Correct certified SUPPORTED | 10 | 34 | 10 | 26 | 0 | 8 |
| Correct left INSUFFICIENT | 26 | 2 | 18 | 2 | 8 | 0 |
| Citation-support accuracy | 0.55 | 0.95 | 0.44 | 0.91 | 0.69 | 1.00 |

| Answer level | Det only (all) | Det+sem (all) |
|---|---|---|
| Incorrect answers (20) flagged | 12 | 16 |
| Incorrect answers not verified | 20 | 20 |
| Incorrect answers wrongly verified | 0 | 0 |
| Correct answers (22) wrongly flagged | 0 | 0 |
| Correct answers verified | 5 (E3 only) | 21 |

Overhead: deterministic 0.44 ms per answer (max 1.3 ms). Semantic: 36 calls, 2.05 s per call on average (73.8 s total; first call includes model load), mean 1.8 s and max 9.4 s of added time per answer.

Real incorrect claims: deterministic checks flagged none (the real errors are misreadings of correct-looking text); semantic left 3 of 4 INSUFFICIENT (not certified) and wrongly certified 1 (the Bloom "this is indicated in the context where it states ..." sentence, whose quotation does exist; arguably my label is debatable there). The real wrong governing-law claim (Delaware incorporation text read as governing law) was kept INSUFFICIENT, not flagged.

## Caveats (do not over-claim)

- Labels are AI-assigned by the implementer, not independent human labels. Small N (42 answers). One semantic run, no repeats, so no variance estimate.
- Synthetic mutations are easy by construction (one clean edit of a true answer); the synthetic numbers overstate real-world detection. Only 4 real incorrect claims exist and detection of them was 0 flagged / 3 not certified.
- The deterministic checks were adjusted after a first run on this same sample (context-scored binding for numbers and dates, wider governing-law patterns, tag-only paragraphs attaching to the previous block, heading-number sentence splitting). The deterministic figures are therefore development-set figures, not held-out.
- Semantic CONTRADICTED can be right for the wrong reason. Both appended "unsupported" claims (arbitration in London; terminate on change of control) came back CONTRADICTED with reasoning that conflated different clauses, although the quoted passage was real. Treat a semantic CONTRADICTED as "flag for review".
- Claims that cite no passage of their own inherit the paragraph or answer citations; at answer scope no deterministic contradiction is attempted.
- Not done: auto-repair, abstention on flagged answers, a production gate, UI, schema changes, model changes, a full regression run, a repeat run of the semantic pass.

## False-positive risks seen or expected

- Context-scored binding (a number or date with the best unique word overlap) can flag a true claim whose supporting figure sits in a chunk not cited. Zero FPs in this sample, but the sample cannot bound the rate.
- Party check: a legitimate alias or a name only in a chunk that was not cited would be flagged if the cited text names other parties.
- Word-number paraphrases across units ("two months" vs "60 days") are not equated, so such a correct claim stays INSUFFICIENT, and a semantic SUPPORTED is refused when a figure is not found.
- A model JSON failure leaves a correct claim unverified (one case: a correct five-party claim).

## Tests

`backend/tests/unit/test_claim_verification_{types,extraction,checks,calculation,semantic,shadow}.py`, 66 + 7 tests, plus the existing query service, config, citation grant and table query tests. Shadow tests assert byte-identical answer, citations and abstain flag with the flag on and off, a raising verifier cannot break the answer, and the default configuration never calls the verifier.
