# Parity harness: golden cases from the deterministic Python intelligence functions

Purpose: pin the current behaviour of the verified pipeline's deterministic functions as language-neutral JSON, so a future Rust port can be diffed against it. This is characterisation, not endorsement: the goldens record what the code does today. No migration is performed and no product code is changed.

All fixtures are invented. No model call, no network call (Ollama address is pointed at a dead port, the real data directory is replaced by a scratch temp dir), the generation ledger is not touched, and no withheld or frozen directory is read.

## Files
- `dump_golden.py`: runs the functions and writes `golden/<suite>.json`; `--check` recomputes and diffs against the committed files (exit 1 on a difference); `--out DIR` writes elsewhere.
- `golden/*.json`: 7 suites, 104 cases: derivation (13), period_scope (28), direction_role (8), enforcement (8), screens_outcome (24), citation_audit (5), table_operations (18). Each case is `{name, input, expected}`; decimals are strings, sets are sorted arrays.
- `gen_schemas.py` and `schemas/*.schema.json`: JSON Schemas of the typed contracts (the plan schema is generated from the live pydantic models); the script validates the goldens against them.

## Run
From the repository root, with a Python that has the document-worker dependencies (the Local_Agent backend venv was used; no new install):

    PYTHONPATH=services/document-worker/src python -I research/intelligence-engineering/2026-12-24-0030/parity/dump_golden.py --check
    PYTHONPATH=services/document-worker/src python -I research/intelligence-engineering/2026-12-24-0030/parity/gen_schemas.py

The table suite ingests tiny CSV fixtures through the production pipeline into a temp dir (takes a few seconds; the Docling parser logs a harmless preset-registration error). Chunk tag hashes and row ids are random per ingestion and are normalised.

## Using it from Rust
For each suite, load the JSON, feed `input` to the Rust function, and compare with `expected` using the same normalisation. A mismatch is either a port bug or a deliberate behaviour change that must be recorded and requalified.

## Limits
Thin coverage (104 cases). Cases include behaviour that may itself be debatable (see `RUST_MIGRATION_PREP.md` section 4). Regenerating goldens after any change in the Python modules is a conscious act: review the diff before committing.
