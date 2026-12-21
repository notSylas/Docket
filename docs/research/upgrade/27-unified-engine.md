# E5: unified adaptive answering engine

Branch `feat/unified-engine` (from `feat/claim-verification` @ `a6126e0`), commits `7e351c8` and `53ebadc`. Not merged or pushed. **Experimental, default off** (`DOCKET_UNIFIED_ENGINE_ENABLED=true`).

## What it is

An orchestration layer, not a new module of intelligence. For each question, without a model call, it chooses which existing capability runs, checks that the evidence covers what the question names, and records both in `QueryResult.unified`.

```mermaid
flowchart TD
    Q["Question + authorized scope"] --> P["Route planner<br/>deterministic, no model call"]
    P --> T["text<br/>ordinary retrieval (default and fallback)"]
    P --> I["identity<br/>E1, one named document"]
    P --> S["structured<br/>E2, cited clause as whole passages"]
    P --> B["table<br/>E3, CSV / XLSX / PDF table operation"]
    P --> M["multi_document<br/>separate evidence per document"]
    B -- "fallback or no plan" --> T
    I --> C["Coverage check<br/>required vs found, one targeted retry"]
    S --> C
    M --> C
    T --> A["Existing answer, citation validation, row checks"]
    C --> A
    B -- "answer or limitation" --> R["Result + route and coverage diagnostics"]
    A --> R
    classDef accent fill:#16A34A,stroke:#16A34A,color:#ffffff
    class P,C accent
```

## Route rules (conservative; anything uncertain is `text`)

| Route | Chosen when | Existing code used |
|---|---|---|
| multi_document | two or more files named, selected by hand, or resolved by E1 | named coverage, identity groups, completeness |
| table | in-scope CSV/XLSX (or a PDF table when scoped to at most a few documents) has structured evidence and the question states an operation or names a row id | `TableQuery` with all its refusals |
| structured | one document, a numbered or quoted clause, a stored structure record | `StructureReader.sections` |
| identity | one document resolved by name; an absent or ambiguous name keeps E1's refusal | `identity_first` |
| text | everything else, history present, explicit agent mode, any failure | unchanged pipeline |

A comparison the classifier would send to the agent moves to the fast path (where per-document evidence guarantees live) unless the caller forced the mode.

## Coverage

Required items are the documents the question names and the clause numbers it cites. After retrieval, each item is checked in the evidence. If something is missing, ONE targeted search per missing item runs inside that item's own authorized versions (never wider, never another document), then the result is reported as found or missing. Free-text sub-questions and column names are not decomposed (not reliably possible with deterministic rules). Missing evidence is reported; nothing is substituted or invented.

## Safeguards (tested through the unified path)

Citation validation, damaged-row refusal, unavailable/superseded/revoked-version refusal, folder and hand-selected scope, and E3 limitations are untouched code; the semantic verifier is not turned on by the unified flag; shadow verification stays independent.

## Smoke test (21 questions, one run each, same scratch library, qwen3:14b)

Reference answers from the E1/E3 specs; grading is by the assistant against them, not independent. 13 CUAD PDFs plus 3 CUAD table PDFs, 4 synthetic CSV/XLSX and 6 FinQA tables were ingested with structured evidence on. Raw logs: `local-archive/e5-unified-engine-2026-12-02/`.

| Measure | Default | Unified |
|---|---|---|
| Fully correct (of 21) | 12 | 19 |
| Confident factual errors | 0 | 0 |
| Incorrect refusals | 5 (s01, s03, s10, b05, x01) | 1 (r09) |
| Partial / incomplete | 4 (a02 month only, b01, b03, b04) | 1 (b04) |
| Answers with correct citations (of those answered) | 14 of 14 | 18 of 18 |
| Required-evidence coverage | not recorded | 14 of 14 items found (4 identity, 6 across 3 comparisons, 4 across 2 clause questions) |
| Retry used | n/a | 0 of 21 (the retry is covered by unit tests only) |
| Latency median / max | 10.7 s / 49.0 s | 9.0 s / 45.9 s |

Routes selected: table 10, identity 5 (incl. 1 refusal of an absent document), multi_document 3, structured 2, text 1 (b04: names not resolvable by E1). One table route fell back to text (r03, correct answer, slower). Latency is skewed: a unit-test run overlapped the early questions.

Regression: r09 (table of contents page of TRAINING) is refused by E3 ("more than one column is headed SECTION") while the default answered correctly.

## Not done / limits

Route choice for table questions rests on regular expressions and the presence of structured evidence; E2 rows are not wired as a separate route (E3 covers row lookups); no decomposition of free-text multi-part questions; b04 shows the E1 name resolution limit (names that appear only in party lines); N=21, single run, assistant grader.
