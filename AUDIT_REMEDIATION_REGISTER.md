# Audit remediation register

Baseline `4b5e3319a48d`; audit reviewed `3716dd35611c`. Synthetic data, scripted or fake models only; no generations. No qualification corpus. Codex began the work; it was reviewed, corrected and completed on 2026-12-24.

## How verification below was run

- Python: `ALPHA_GEN_CAP=0 ALPHA_GEN_LOG=/tmp/... PYTHONPATH=<worktree>/tooling/alpha:<worktree>/services/document-worker/src /home/pc/Desktop/Rajdeep_Dev/Docket/services/document-worker/.venv/bin/python -m pytest <files>` from `services/document-worker`.
- Rust: `cargo test --offline --locked -p docket-proto -p docketd --no-fail-fast` with `DOCKET_OCR_VENV` set to the Docket checkout's venv.
- Browser tests need `services/browser-worker/.venv`: copied in temporarily and removed. With it, the kernel suite gives 167 passed, 8 failed; the same 8 (mnemosyne/nexus, need the isolated display) fail on the untouched baseline (baseline 166/8, one test added here).
- Merged with `recovery/intelligence-2026-12-24` (no overlapping files). Merged result: `cargo test --workspace --offline --locked --no-fail-fast` all green except those 8. `pytest tests/unit` 6197 passed, 4 skipped. `pytest tests/e2e` (real docketd and worker protocol, scripted model; `target/debug/docketd` linked temporarily) 28 passed, 2 failed: `test_11c` and `test_11d` time out on the untouched baseline too (below).
- Open, pre-existing: `injection.flagged_spans` is roughly quadratic on a very large passage (8 s for one 20,000-character word), which is what `test_11c`/`test_11d` hit. The publication gate screens each cited passage once more.

## Review corrections to the handed-over diff

- The A04 change made `validate_citations` call an answer uncited when any one line lacked a tag. The fast path abstains on that, so an ordinary answer with a lead-in or a tag on its own line was refused outright (11 of 15 recorded strict-correct prose answers have such a line). Reverted to the answer-wide meaning there; per-claim coverage stays in the final audit, and publication is proved line by line.
- The A03 rule published a draft only when it equalled a whole passage, so every restatement became quotations. Replaced by the support check described under A03.
- The daemon closes a result carrying `uncited_answer`; a checked or quoted answer kept that draft finding and would have been withdrawn. The finding is now dropped once the published text is established.
- The A13 sandbox broke Chrome (the `/etc/alternatives` link was bound as a file): 22 browser tests failed. Fixed.
- The A01 identity change lost "superseded by new version" on follow-ups (evidence is stripped before the replacement is matched). Fixed.
- The A02 change dropped the rejected ids from the worker's own audit record (an existing INT-05 assertion). Restored; only codes are serialized.
- The A09 change killed a starting worker when a short-deadline caller expired, and re-queued the health refresh every few hundred ms, making one API test fail about 4 runs in 10. Fixed.
- The new `Citation.document_id` field did not compile with the legacy desktop tests on the merged tree; ids now travel in `AskResult.citation_documents`.
- The A02 change also stopped the daemon forwarding deltas, failing 7 existing API tests. Forwarding restored: the worker now sends answer text only after its final checks.

## A01 — P1

- Root cause: display names used as scope capabilities and inferred replacement identity.
- Baseline reproduction: `python3 -B /tmp/docket-remediation/baseline_rust.py` (0); original scope block admitted `hidden-v` for another `report.txt`.
- Files: resolver.py; query/service.py; interfaces/worker.py; analysis/observe.py; docket-proto/api.rs; kernel/{store,mod,envelope,capabilities,followup,workflows,web}.rs; kernel worker fixture; tests/authz/mod.rs.
- Change: authoritative document IDs propagate (in `AskResult.citation_documents`, chunk id to document id) into stored evidence; selection checks IDs, requires successful current validity; follow-up scope and replacement checks use stable identity. Legacy history without identity is excluded from selected context.
- Regression: new same-basename planner/response test; existing scope-narrowing and authorized positive cases retained.
- Verification: `--test kernel authz` 11 passed (includes the same-basename planner/response test); `-p docketd --lib` 150 passed; follow-up replacement test passes.
- Status: fixed.
- Residual risk: history stored before this change carries no document identity and is not reused as context; it needs re-asking.


## A02 — P1

- Root cause: mixed-source failures were cleared; draft text/citations/diagnostics remained publishable.
- Baseline reproduction: prescribed Python + `-B /tmp/docket-remediation/baseline_python.py` (0) showed `unauthorized=false`, rejected `feed02`, retained synthetic private phrase.
- Files: query/service.py; docket-proto/api.rs; docketd/tasks.rs; tests/unit/test_audit_publication.py.
- Change: any unresolved or out-of-scope citation closes the whole draft, including a mix of authorized and rejected ones (the INT-05 test that kept such an answer as partial now requires withdrawal). Rejected ids stay in the worker's audit record, which is not serialized. The worker streams only the final checked answer; the daemon independently closes reported authorization failures.
- Regression: mixed-source fault injection, absent private text and all citations/grants, rejected ids absent from everything serialized; existing positive numeric service case retained.
- Verification: `tests/unit/test_audit_publication.py`; `-p docket-proto` `publication_closes_failed_checks_and_keeps_limited_quotations`; `-p docketd --lib tasks` closed-surfaces test; `--test api` 74 passed.
- Status: fixed.
- Residual risk: the daemon does not re-filter worker deltas; it relies on the worker contract (tested in Python). UI and speech not run.


## A03 — P1

- Root cause: lexical/figure matches were treated as proof of arbitrary generated prose; semantic verifier shadow-only.
- Baseline reproduction: prescribed Python + `-B /tmp/docket-remediation/baseline_python.py` (0): confidentiality waiver contradiction accepted as complete, no violations.
- Files: query/{service,prose_support,claim_coverage,citation_audit}.py; core/config.py; tests/unit/test_audit_publication.py; docket-proto/api.rs; kernel/followup.rs.
- Change: a draft is published unchanged only when every line is (a) a whole sentence of a cited passage (articles, each/every and plurals aside) with no exception or contrast opening the next sentence; (b) one table cell named by row label and column heading with a closed vocabulary; (c) a figure statement: every figure printed in a cited passage or recomputed by the audit, no negation, permission, obligation, cause or exception word, the source sentence unqualified, and shared names in the same order; or a source line, Docket note or short lead-in. Only trusted (unquarantined) passage text counts. Otherwise the cited passages are quoted whole with recomputed arithmetic, marked partial. Answers built by code (table engine, referent clarification, document lookup, unreadable table) are not gated. With the gate on, no draft is streamed; the checked answer is sent once. Quoted answers give the kernel no figures to reuse.
- Setting: `publication_gate` (default on, `DOCKET_PUBLICATION_GATE`). Off publishes unproved prose; it is for diagnosis and for tests of other stages. Those tests carry `@pytest.mark.without_publication_gate` with assertions unchanged (compute_stage, identity_first_service, query_service, table_rows, coverage_guard, claim_verification_shadow, ingestion/test_analytical_context routing tests with stubbed uncited answers, and one authz-metadata test whose two replies quote different authorized files purely by stub retrieval order, with or without the unauthorized files present).
- Regression: negation, reversed permission, causal overclaim, swapped parties, omitted exception (inline, next sentence, wrapped line), uncited tail, rejected-source prose, wrong row/column/unit/group, figure-guard counterexamples, through `QueryService.ask`; restated sentence, named cell, arithmetic and bare figure published.
- Verification: `tests/unit/test_audit_publication.py`; offline replay below.
- Status: fixed (no audit counterexample is published); usefulness cost below.
- Residual risk: (c) is not entailment. A figure statement rests on the citation audit's figure and binding checks plus those guards, so a wrong attribute or period stated around a printed figure can pass if the audit does not bind it. Replay of recorded final answers (27 strict-correct): 12 table-engine (not gated), 15 prose: 2 unchanged (18-days leave, TV04), 13 full quotation (5 keeping the value as recomputed arithmetic), 0 refused. This is a pessimistic bound, because recorded excerpts are cut at 400 characters for most of them and several figures fall outside the cut; full passages were not replayed. Known genuine quotation causes: superlatives and synonyms (MX05, DX02), words the source lacks, "due to" read as a cause (TV10). An exception stated in a later separate sentence without a contrast word is not detected.


## A04 — P1

- Root cause: compiler/validator stopped after any valid answer-wide tag; uncited claims were skipped.
- Baseline reproduction: prescribed Python + `-B /tmp/docket-remediation/baseline_python.py` (0) accepted uncited contradictory second sentence as complete.
- Files: query/{citations,claim_coverage,citation_audit,service}.py; tests/unit/test_audit_publication.py; docket-proto/api.rs.
- Change: every line, bullet and table row is checked in the final audit; a tag covers the sentences before it on its line, a tag-only line the untagged lines above it; other uncovered claims are a violation (computed-figure lines excused), and A03 publishes no line without its own proof.
- Regression: cited first line plus uncited last sentence/bullet/table row; compiler attributes supported second sentence even when first already tagged.
- Verification: `test_audit_publication.py`, `test_compile_citations.py`, `test_verification_enforcement.py`.
- Status: fixed.
- Residual risk: segmentation is punctuation-based (abbreviations may split a claim, which then falls back to quotation).


## A05 — P1

- Root cause: audit, version lookup, completeness and unit exceptions retained the unchecked draft.
- Baseline reproduction: prescribed Python + `-B /tmp/docket-remediation/baseline_python.py` (0): injected audit exception returned only `audit_unavailable`; answer not replaced.
- Files: query/service.py; docket-proto/api.rs; docketd/tasks.rs; tests/unit/test_audit_publication.py.
- Change: mandatory-check failures close text/citations/grants and draft metadata with VERIFIER_UNAVAILABLE/infrastructure_failure. Rust independently closes reported verification failures. Draft deltas suppressed.
- Regression: citation audit, version roles, completeness, referent and unit-check exceptions; no original figures or exception secret in returned surfaces.
- Verification: audit, version-role, completeness, unit, referent and support-check fault injection (Python); daemon closure in `-p docket-proto` and `-p docketd --lib`.
- Status: fixed.
- Residual risk: UI and speech surfaces not exercised.


## A13 — P1

- Root cause: `--ro-bind / /` exposes every unmasked readable host path; headed mode uses ambient desktop credentials/socket.
- Baseline reproduction: `python3 services/browser-worker/test_sandbox_policy.py` (1): all 3 tests failed; exact captured bwrap argv included root bind and ambient X0. Fake bwrap executes nothing; no host canary/library/profile read.
- Files: services/browser-worker/{sandbox.sh,README.md,test_sandbox_policy.py}.
- Change: empty tmpfs root with a runtime/library/font/Chrome allowlist, links kept as links; only worker, session and state directories mounted. Headed mode (opt-in `DOCKET_KERNEL_WEB_HEADED=1`) now needs an explicit disposable `DOCKET_BROWSER_DISPLAY`.
- Regression: exact headless/headed argv, no root/opt/data/var-lib broad mounts; ambient/missing headed display refused; explicit private headed path accepted.
- Verification: `test_sandbox_policy.py` 3 passed; `test_adapter.py` 14 passed with real Chrome; kernel browser tests as above; a scratch canary outside the session and `/etc/passwd` are not visible inside.
- Status: fixed (headless). Headed mode not run.
- Residual risk: the allowlisted system runtime and Chrome stay readable; a visible browser on the owner's desktop is no longer possible.


## A06 — P2

- Root cause: unit-repair code had branches for missing scales/measures but no standalone-currency branch.
- Baseline reproduction: prescribed Python + `-B /tmp/docket-remediation/baseline_python.py` (0): table Fee (USD), answer 275, no unit repair/error/audit violation.
- Files: query/verification.py; tests/unit/test_audit_publication.py.
- Change: attach the uniquely declared currency when missing, including when scale is already stated; preserve explicit currency and report contradictory declarations through existing checker.
- Regression: USD/EUR only, currency plus scale, existing scale/missing currency, already explicit and wrong currency.
- Verification: `ALPHA_GEN_CAP=0 ALPHA_GEN_LOG=/tmp/docket-remediation/generations.jsonl PYTHONPATH=/home/pc/Desktop/Rajdeep_Dev/Docket-codex-remediation/tooling/alpha:/home/pc/Desktop/Rajdeep_Dev/Docket-codex-remediation/services/document-worker/src /home/pc/Desktop/Rajdeep_Dev/Docket/services/document-worker/.venv/bin/python -m pytest tests/unit/test_audit_publication.py tests/unit/test_compile_citations.py tests/unit/test_verification_enforcement.py tests/unit/test_citation_grants.py -q` from services/document-worker (0, 53 passed).
- Status: fixed (standalone-currency omission).
- Residual risk: ambiguous repeated values/units are not guessed or converted; prose the support check cannot establish is quoted.


## A07 — P2

- Root cause: exact fixed-point arithmetic was followed by f64 ordering/equality.
- Baseline reproduction: `python3 -B /tmp/docket-remediation/baseline_rust.py` (0) reported no change/no difference for a nonzero `0.00000001` gap at `100000000000`.
- Files: crates/docketd/src/kernel/{tools,compare}.rs.
- Change: derive exact ordering for fixed-point Decimal; use the same representation for operands, zero/negative bases, direction, equality and arithmetic.
- Regression: below-f64-ULP values in both directions; negative values; equality/zero; narrative and structured value agreement; existing percentage tests retained.
- Verification: `CARGO_TARGET_DIR=/tmp/docket-codex-target DOCKET_OCR_VENV=/home/pc/Desktop/Rajdeep_Dev/Docket/services/document-worker/.venv cargo test --offline --locked -p docketd --lib kernel::compare` (0, 9 passed).
- Status: fixed.
- Residual risk: existing calculator range (absolute value <= 10^12) and eight-place rounding remain; percentages smaller than supported precision still round to zero.


## A09 — P2

- Root cause: relative execution timeout excluded admission/channel/startup/reply queues.
- Baseline reproduction: prescribed Rust env + `cargo test --offline --locked -p docketd --lib worker::deadline_tests` (101, 2 failed): reply accepted after 10ms budget; full channel exceeded 80ms outer bound.
- Files: crates/docketd/src/{tasks,worker,health}.rs.
- Change: absolute monotonic deadline carried from submit through task admission and worker channel/startup/exchange; expired queued calls are dropped before worker dispatch; a call already dispatched is answered by the supervisor, after the worker's state is settled (evidence e2e `test_09`). Worker startup keeps its own limit. The health refresh alone counts its budget from the write (`from_write`), as before, so one call is queued at a time.
- Regression: queued admission, supervisor queue, slow worker startup, delayed reply and full channel.
- Verification: `-p docketd --lib` (150 passed, includes these); `--test api` 74 passed; `never_answering_health_is_not_a_kill_reason_by_itself` 10 of 10 after the fix (that test is timing-sensitive on the baseline too).
- Status: fixed.
- Residual risk: process cleanup may continue after caller deadline; it must retain ownership and cancellation semantics.


## A10 — P2

- Root cause: the reaper unlinked the socket path whenever its own service was dead, without checking what was at the path.
- Baseline reproduction: mocked probe deleted a replacement endpoint.
- Files: packaging/launcher/docket-reaper.py; tests/unit/test_reaper_socket_ownership.py.
- Change: remember the socket file identity while the service lives; unlink only that same file and only when nothing answers on it; skip the group signal when the leader pid now belongs to another process.
- Verification: `test_reaper_socket_ownership.py` 3 passed (real sockets, owned `sleep` processes).
- Status: fixed.
- Residual risk: a small window between the connect check and unlink; packaging lifecycle harness not run.


## A12 — P2

- Root cause: status hard-coded simulated=true even for LinuxProvider.
- Baseline reproduction: direct current-source branch probe confirms linux-atspi constructor plus unconditional status true. No real display/input initialized.
- Files: crates/docketd/src/kernel/computer.rs.
- Change: Provider exposes simulated capability (unknown/default false, fixture true, Linux false); status derives it. Corrected misleading fixture-only comments and explicitly reports owner-global observation scope.
- Regression: disabled/fixture/Linux status serialization without opening Linux backend; positive fixture selection/revocation retained.
- Verification: prescribed Rust env + `cargo test --offline --locked -p docketd --lib provider_metadata_tests` (0, 2 passed).
- Status: fixed.
- Residual risk: real disposable-display input delivery is not tested or claimed; native approvals and per-step validation unchanged.


## A14 — P2

- Root cause: provisioning used string prefix `127.` and redirect-following urllib openers instead of inference URL policy.
- Baseline reproduction: prescribed Python + `-B /tmp/docket-remediation/baseline_python.py` (0): `http://127.untrusted.invalid:11434` accepted without remote consent; no DNS/request.
- Files: infra/models/manager.py; infra/inference/provider.py; tests/unit/test_model_manager_policy.py.
- Change: provisioning reuses normalized HTTP(S)/IP policy; malformed ports, userinfo, whitespace, query/fragment rejected; both list and pull use shared no-redirect handler.
- Regression: 127-prefixed DNS, IPv4/IPv6 loopback, explicit remote consent, remote refusal, malformed/userinfo URLs, all redirect codes and scripted list/pull. Refusal asserts opener is never constructed.
- Verification: `ALPHA_GEN_CAP=0 ALPHA_GEN_LOG=/tmp/docket-remediation/generations.jsonl PYTHONPATH=/home/pc/Desktop/Rajdeep_Dev/Docket-codex-remediation/tooling/alpha:/home/pc/Desktop/Rajdeep_Dev/Docket-codex-remediation/services/document-worker/src /home/pc/Desktop/Rajdeep_Dev/Docket/services/document-worker/.venv/bin/python -m pytest tests/unit/test_model_manager_policy.py -q` from services/document-worker (0, 21 passed). All urllib I/O scripted.
- Status: fixed.
- Residual risk: explicitly consented remote hosts remain permitted; redirects are refused even for those hosts.


## R01 — P2

- Root cause: concurrent copy/download installers shared mutable destination.part without ownership across hash/rename.
- Baseline reproduction: prescribed Python + `/tmp/docket-remediation/r01_baseline.py` (0): synchronized actual copy_verified calls yielded one FileNotFoundError and one success; only synthetic scratch bytes.
- Files: infra/models/manager.py; tests/unit/test_model_install_concurrency.py.
- Change: persistent per-destination interprocess flock protects partial-state ownership and verified promotion. Recheck verified completion after acquiring it. Never unlink lock inode on release.
- Regression: two simultaneous copies; download versus copy (scripted urllib); two processes; corrupt and interrupted part recovery with checksum enforcement intact.
- Verification: `ALPHA_GEN_CAP=0 ALPHA_GEN_LOG=/tmp/docket-remediation/generations.jsonl PYTHONPATH=/home/pc/Desktop/Rajdeep_Dev/Docket-codex-remediation/tooling/alpha:/home/pc/Desktop/Rajdeep_Dev/Docket-codex-remediation/services/document-worker/src /home/pc/Desktop/Rajdeep_Dev/Docket/services/document-worker/.venv/bin/python -m pytest tests/unit/test_model_install_concurrency.py tests/unit/test_model_manager_policy.py -q` from services/document-worker (0, 25 passed).
- Status: fixed.
- Residual risk: Linux advisory locks require cooperating installers; external same-owner file tampering is outside this concurrency contract. A stalled installer keeps its lock until exit; no model/network operations were exercised.


## R03 — P2

- Root cause: the query paths used the write-capable engine that also runs migrations and removals.
- Files: core/db/engine.py; interfaces/cli/context.py; interfaces/worker.py; tests/unit/test_query_reader_role.py.
- Change: query, evidence, list and analysis paths use a SQLite `mode=ro`, `query_only` connection; startup and `documents.remove` keep the writer.
- Verification: `test_query_reader_role.py` (writes rejected, reader sees commits, a whole question runs read-only, removal keeps the writer); worker tests.
- Status: fixed for the database connection.
- Residual risk: the Python process still has filesystem authority; this is not an OS sandbox.


## R04 — P2

- Root cause: the experimental Qwen scripts signalled whatever pid a shared file named, from any library's stop.
- Files: services/inference/{llama,qwen4}.sh; services/inference/test_lifecycle.py.
- Change: pid plus process start time is recorded and checked before signalling; `qwen4.sh stop` leaves a server started for another library running.
- Verification: `pytest services/inference` 5 passed (owned `sleep` processes, no model).
- Status: fixed (a second library cannot start while one holds the ports, so no multi-client lease was added).
- Residual risk: pid files in the previous one-number format are ignored, so a server started before this change must be stopped by hand.


## R05 — P2

- Root cause under investigation: computer observation, selection and revocation use one local-owner-global state, not keyed-session capabilities.
- Reproduction on baseline: route/source trace confirms no session-key check on observation/selection/revoke and one shared selection. Same behavior exercised by two logical clients using the real Computer/Fixture state (no display or model).
- Files: crates/docketd/src/kernel/computer.rs (trust-model comments and explicit status scope/session_isolation metadata).
- Regression: shared fixture selection is visible to both clients; either owner client can emergency revoke; status explicitly says local_owner/session_isolation=false. Native approval and gesture validators unchanged.
- Verification: prescribed Rust env + `cargo test --offline --locked -p docketd --lib provider_metadata_tests` (0, 2 passed).
- Status: not reproduced as a security defect under documented same-OS-owner trust model; owner-global behavior confirmed and made explicit.
- Residual risk: keyed sessions are not a hostile-client desktop isolation boundary. Delegation to mutually untrusted clients requires a separate session-capability design; no such feature added here.

