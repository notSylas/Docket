# WP-4 Authorization metadata isolation

## Defect
In the independent qualification a multi-turn planner proposal named an unauthorized export file. No content was used, but the file NAME reached the model.

## Root cause (verified)
The kernel (crates/docketd/src/kernel) built the planner state from the WHOLE library, ignoring the client's selection (`TurnRequest.documents`, `source_id`):
- `Kernel::titles()` (documents.list, limit 30) fed `state["documents"]` (cognition.rs) and `state["library_documents"]` (mod.rs) in every planner prompt.
- `Kernel::inventory()` / `Kernel::library()` were unscoped and used by `documents.list` (user-visible listing), `named_in`, pinning a document named by the planner, `observe`, `compare`, `bound_version`, and follow-up family detection (followup.rs `library`).
- Earlier turns whose evidence came from a document outside the current selection stayed in `Context::state()` (recent actions, results, answers), so a scope switch still showed the earlier document's name and figures.
- The turn envelope's `followup.dropped[]` returned the name and version id of out-of-scope references to the client.
Worker side: when a question named a file outside the selected scope, the refusal result echoed the file's canonical display name in `scoped_to`.

## Fix
Authorization is applied before any name is enumerated.
- New `Authz` (documents + source, from the request) held by `Run`; `Run::library/inventory/titles` filter by it. The Kernel-level unscoped `inventory` was removed; `Kernel::library` is only reachable through the filtering wrappers; the title cache stores (id, source, name) and is filtered on every read (limit 500 when a selection exists so authorized names are not truncated).
- Earlier turns resting on evidence from a non-selected document are dropped from the planner context (names, results, figures), for document and source selections.
- `envelope::redact_out_of_scope` clears name and version id of out-of-scope dropped references (action id and reason stay).
- Worker (`services/query/service.py`): both "named file is outside the selected scope" refusals return `scoped_to=None`.
- No selection (whole library): unchanged; the worker still lists only ready, non-revoked, non-tombstoned documents.

## Tests (synthetic documents with ZZ-SECRET-MARKER-7741 in names, titles and contents)
- crates/docketd/tests/authz/mod.rs (7 tests; fixture worker gained a `secret` flag with two unselected documents, a scope-aware engine and scope-limited clarification candidates): planner prompts for a document selection and a source selection; scope switch after an unselected-document answer; library listing; version clarification and follow-up switch list only authorized versions; a question naming an unselected file is asked only inside the selection; whole-library behaviour unchanged. All captured model requests and replies are scanned for the marker.
- services/document-worker/tests/unit/test_authz_metadata_isolation.py (10 tests; real QueryService, request-capturing gateway, every generate/embed request plus results scanned): single and history questions across selections, table/export phrasing, partial and full unauthorized names (no canonical name in `scoped_to`), question naming the unauthorized file, whole-library scope with revoked and tombstoned sources.
- Suites: cargo test -p docket-proto -p docketd all pass (kernel 153). Environment notes: the 7 nexus tests need DOCKET_OCR_VENV pointing at a document-worker venv (the worktree has none); one lib test (`actions::tests::a_restart_never_resumes...`) failed once and passed on rerun (flaky under load).

## Residual exposure
- A user who types an unselected file's exact name still gets the existing "outside the selected folder" refusal, which confirms a file of that name exists (existing tests depend on that text; not changed).
- Background task/workflow runs (supervisor) have no per-turn selection and use the whole library as before.
- `/v1/documents` client listing is the client's own library view, not model-facing; unchanged.
- Earlier turns' stored answers remain in the conversation record; they are only withheld from the planner and follow-up context when out of selection.
