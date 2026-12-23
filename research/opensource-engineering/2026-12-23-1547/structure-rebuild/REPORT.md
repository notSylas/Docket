# docket structure-rebuild verification (2026-12-23)

Command: `docket structure-rebuild [--limit N]` -> `services/structure/build.py::rebuild_stale`. It re-parses the stored
original of every *document* (PDF/DOCX) structure record whose `builder_version` is older than `BUILDER_VERSION` ("5") and
atomically rewrites that one JSON file under `evidence_store/structure/v<schema>/`. It does not touch chunks, units, FTS,
vectors or the database, and uses no model or embedding service. Workbook and CSV records are never rebuilt (no INT-03 reading).

Method: isolated library built per test in pytest `tmp_path` (DOCKET_DATA_DIR set to a scratch dir, asserted != the real
`~/.local/share/docket`), from synthetic DOCX/XLSX/CSV; FakeInferenceGateway and heuristic tokenizer; records aged by
rewriting `builder_version`. A manual `structure-rebuild` against an empty scratch data dir under the session scratchpad ran
cleanly ("0 stored ... older than builder 5"). Model ledger unchanged (150 lines).

Tests: `services/document-worker/tests/unit/ingestion/test_structure_rebuild.py` (17 pass, ~11 s).

| Property | Result |
|---|---|
| Originals byte-identical (library files and `objects/` hashed before/after) | PASS |
| Versions, units, chunks, FTS rows, fts_chunk_map, vector chunk ids unchanged | PASS (full snapshot equality) |
| Stable source/version identity, content hash, node ids (st/sc/sr/ss/sn) | PASS: rebuilt record equals the original build except `builder_version` |
| Citations: row/block passages and locators equal; every passage is a stored chunk | PASS (DOCX/XLSX/CSV; no PDF bbox case: needs LibreOffice, covered by the existing INT-03 test) |
| Repeatability: second run is a no-op, no file bytes or mtimes change; forced re-build is byte-identical | PASS |
| Failure recovery: exception for one record (others rebuilt, failed one left stale and readable, rerun converges) | PASS |
| Failure recovery: kill (BaseException) during the atomic replace: old record intact, no `.tmp-*`, rerun converges | PASS |
| Missing/changed original: record left as it was, reported as failed | PASS |
| Non-active source (revoked/tombstoned/missing): not rebuilt | PASS |
| Scope: rebuild inside a narrowed evidence scope | DEFECT, fixed (below) |
| Reader honours scope after rebuild | PASS |
| Context: stripped unit preamble is restored (heading and lead-in sentence), header names kept, TableEngine sums with units (EUR millions, thousands) | PASS |
| CLI: `--limit`, counts, "0 stored" when nothing is stale | PASS |

## Defect fixed
`build_for_version` ran `load_chunks`, which honours the caller's evidence scope. Called inside a scope that did not permit
the version it silently stored a record with every passage unlinked (coverage 0.0) over a good one. Now it raises
`StructureUnavailable` ("outside the current evidence scope"), the record is left as it was and `rebuild_stale` reports it as
failed. The CLI itself runs unscoped, so this affected only in-process callers (e.g. a daemon task inside a query scope).

## Observations (not fixed)
- Only `kind == "document"` records are listed as stale; if a future builder bump changes workbook/CSV output they will not be found.
- Passages of a rebuilt record are linked to the *current* chunks by word matching; if chunking is later regenerated, the
  structure record must be rebuilt (builder version does not capture chunk-recipe changes).
- No PDF page/bbox rebuild case was run here (no soffice in the deterministic path).
