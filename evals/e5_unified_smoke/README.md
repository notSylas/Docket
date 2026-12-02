# E5 unified engine: integration smoke test

Runs 21 existing questions (CUAD contracts, CSV, XLSX, PDF tables, multi-document comparisons, numbered clauses)
once with the default pipeline and once with `DOCKET_UNIFIED_ENGINE_ENABLED=true`, in the same scratch library, so
the route chosen, the evidence coverage, the answers and the latency can be compared.

This is an integration smoke test, not a held-out qualification: small N, one run per configuration, and the
reference answers come from the earlier E1 and E3 specs. Grading is not automated beyond a keyword pre-check.

| File | Purpose |
| --- | --- |
| `spec.json` | Question ids, questions and reference answers (public CUAD, FinQA and synthetic data only) |
| `build_corpus.py` | Writes the corpus: synthetic CSV/XLSX (fixed seed), six FinQA tables as XLSX, CUAD PDFs from the public CUAD zip |
| `run_smoke.py` | `ingest` the corpus into a scratch library, then `ask` every question under both configurations |

```
WORK=/path/outside/the/repo
python build_corpus.py $WORK CUAD_v1.zip finqa/test.json
DOCKET_DATA_DIR=$WORK/lib DOCKET_STRUCTURED_EVIDENCE=true python run_smoke.py ingest $WORK
DOCKET_DATA_DIR=$WORK/lib python run_smoke.py ask $WORK        # appends to $WORK/raw.jsonl
```

`DOCKET_DATA_DIR` must be a scratch directory: the script refuses anything but `WORK/lib`. Raw answer logs stay
in `WORK` and are not committed.
