# Independent mixed-document screening protocol — DOCKET-SEM-CAND-2026-12-17-C

Status: PREPARED, NOT EXECUTED. Requires founder approval of a new inference budget. No reserved or founder-library material was read to write this.

## Preconditions
1. Founder approves (a) the candidate source state (commit or hashes in MANIFEST.json) and (b) a numeric generation budget N (suggest 150: 60 questions x ~1 generation, plus follow-ups and headroom).
2. Questions are authored fresh by someone who has not seen the candidate's dev cases, sealed (hash-committed) BEFORE the run, and never executed against any earlier candidate. Reuse of any exposed dev case (the 8 matched requests, the 5 follow-up checks, tests' strings) is disqualifying.
3. A baseline arm (production defaults, same corpus, same models) runs the identical questions; arm order alternated; models warmed once, digests verified equal.

## Corpus (synthetic, scratch only)
Text-only (PDF/DOCX/TXT), table-only (CSV/XLSX incl. a multi-sheet and a PDF table), and mixed documents; at least two sources that conflict, two near-duplicate versions, one unit-bearing and one currency-scaled sheet, one source later revoked (authorization control). Never the founder library.

## Question set (suggested 60; minimum per class in brackets)
- Ordinary prose, incl. questions with dates/numbers/"may"/"march" that are NOT calculations [10]
- Single-table lookup and aggregate [10]
- Spreadsheet arithmetic in varied phrasing: sum, difference, ratio, percent-of, percent change, "how much more", "subtract", "total", "combined" [12]  <- targets the known keyword-gate limitation  (the arithmetic-fallback correction of candidate C is verified here)
- Cross-document / cross-table [8]
- Conversational follow-ups, 2-4 turns, mixing prose and calculation, switching back and forth; every turn uses the daemon's ACTUAL previous answer as history [10]
- Controls: ambiguity [3], source conflict [3], unsupported calculation (compound-unit ratio, computed-result reference, percentage addition, missing period, wrong year) [5], authorization (revoke a source between turns; scope boundary) [3]

## Execution rules
- Real Rust daemon + Python worker via the launch recipe in MANIFEST.json; scratch library; ingestion confirmed failed=0 first.
- A new ledger file; every `ollama.generate` dispatch recorded BEFORE invocation including retries and verification calls; the harness refuses to start a call over budget. Embeddings counted separately. Zero repairs outside the ledger.
- No prompt, flag or code edits mid-run. Any harness fault => document and rerun that item only with the extra calls counted.
- Raw daemon responses, citations, timings and per-request call counts saved verbatim.

## Grading (two independent axes, graded blind to arm)
1. Strict correctness: final answer matches the sealed gold exactly in value/unit/period/entity; a correct refusal on a control counts as correct; any extra unsupported claim => not strict.
2. Evidence support: every cited chunk/cell actually supports the figure; citations resolve to authorized, current versions; provenance operands match the gold cells.
Report counts per class and per arm, with wrong-confident answers and false refusals listed separately. Two graders; disagreements resolved in the open and recorded.

## Reporting
- Successful-answer latency (median, p90) reported separately from refusal latency; model-load excluded and noted.
- Generation count per request and total vs budget.
- Pass thresholds to be set by the founder BEFORE the run (suggest: zero wrong-confident answers on controls; no regression vs baseline on the prose class; semantic arm strictly >= baseline overall).
- Output location: research/screening-<date>/ with ledger, raw, summary, grades, gold-hash proof.
