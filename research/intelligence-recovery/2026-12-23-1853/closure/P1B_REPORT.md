# P1-B: rounded derivations, scale words, flaky tests, trace propagation, authorization

No model generation was made (generation ledger still 437 lines). Stub gateways and invented fixtures only. P0-A work (enforcement.py, period_scope.py, `AskResult::enforce_verification`, `followup::usable`) is untouched and its tests still pass.

## 1. MP10 (rounded division)

Evidence: `level-c-round2/raw/MP10.json`. Operands 67,446 (table "Trust total / Year 2024", chunk 6970324e) and 612 (prose, chunk 560793f0) are both cited. 67,446 / 612 = 110.20588235..., so the 2-place rounding 110.21 is correct and was already accepted by `derivation.verify` (it appears in `checked["derivations"]` as a ratio of two passage operands).

The first causal mechanism is not the rounding: the only figure in `unsupported_figures` was `110.2057`, the model's prose intermediate "110.2057...". The true expansion is 110.2058823..., so the truncation is 110.2058 and the rounding 110.2059; 110.2057 is wrong in the last digit. The audit was right to reject it. The brief's premise ("the derivation was correct, 110.2057 truncation") does not hold: the intermediate was an arithmetic error. Status `partial` with the "Not established: 110.2057" note was the correct verdict for that answer (and after P0-A the figure is withdrawn).

Real defect found while reproducing: a CORRECT explicit truncation ("110.2058...") was also rejected, because `derivation._rounds_to` only accepted half-up / half-even rounding at the stated decimals (110.2058 vs 110.2059). Fixed in `derivation.py`:
- `Occurrence.truncated`: set only when the figure is followed by an explicit continuation mark (`...` or the ellipsis character). `_rounds_to(..., truncated=True)` additionally accepts the exact result truncated toward zero at the stated decimals. Without the mark a truncation is not a correct rounding and is still rejected.
- The derivation record now keeps `displayed_decimals` and `rounding` ("rounded" | "truncated") next to the exact Decimal operands, operation and operand provenance.
- New check `_written_operator_agrees`: when the answer writes `a OP b = t` over exactly the operands and result of the chosen derivation, the written operator (÷ / × * + - minus) must belong to the derivation's operation. Before this a right number under a contradicting written operation ("67,446 × 612 = 110.2058") was accepted because the verifier searched operations from the question's cues only.

Tests (`tests/unit/test_derivation_rounding.py`, 20): positives (marked truncation with `...` and ellipsis char, 4/3/1-place and long roundings, record contents) and mutation pairs that stay rejected: last-digit off by one in truncation (the original 110.2057), off by one in rounding (110.2060), truncation without the mark, wrong direction (110.20, 110.22), wrong digit (110.31), wrong operand (621), wrong operation shown (product, difference), operand not cited (table passage removed), wrong unit (GBP).

## 2. Strict xfail (scale word vs caption)

Mechanism: nothing compared a scale word the answer attaches to a figure ("150 USD millions") with the scale the cited table's caption/header declares ("(USD thousands)"). `derivation._unit_ok` only compares scales among operands of a derivation, and `check_unit_dimension` only looks at currency vs non-money questions.

Fix (`verification.declared_scale`, `verification.check_scale_agreement`, called from `citation_audit._selection_checks`): for every figure the answer gives with a scale word, find where cited passages print that figure (table cells with the table's caption+header scale; prose outside tables with an adjacent scale word). If the passages declare scales for it and none equals the stated one, and no passage prints it with an undeclared scale, the answer gets `figure_unbound` with the figure listed in `unsupported_figures` and `checked["scale_mismatch"]`, so the existing P0-A enforcement removes it. Unknown or undeclared scale is never a mismatch; a header declaring two scales is "undeclared". No threshold or validator weakened. The xfail is now a passing test (mismatch rejected, billions rejected, agreeing scale and no scale accepted, declared-scale parsing).

## 3. Flaky tests (causes)

(a) `test_semantic_integration::test_other_period_or_classification_is_not_false_conflict[...]` and (b) `test_table_alternatives::test_a_label_on_two_rows_...`: same cause. Answers carry citation markers `[A.csv #chk_<8 hex>]`; the hex is a content hash that differs per run (observed in two consecutive runs: `chk_d1898851`, `chk_9852c949`). Assertions such as `'20' not in answer...` and `"258" not in answer` look at the whole text, so a hash containing those digits fails the test (probability per answer roughly 4-5 percent for a two-digit string over four 8-hex tags). Not shared state or ordering. Fix: test helper `tests/unit/_plain.py::plain()` strips citation markers; applied to every `"<digits>" not in <answer>` assertion found by grep in 13 test files (about 40 assertions; prompt/blob/list assertions deliberately left alone). Deterministic proof: `test_plain_helper.py` builds an answer whose markers contain "20" and "258" and shows raw assertions would fail while `plain()` ones pass; 30 repetitions of the four repaired parametrized tests all passed. The legitimate test fix is on the test side only; no product code changed for this.

(c) `mnemosyne::a_deadline_reminder_fires_once_and_not_again_after_a_restart`: wall-clock dependence, confirmed. A reminder for a saved deadline is set for 09:00 local on the day before the deadline (`schedule_turn.rs`: `clock::at(y, m, d-1, 9, 0)`). The test moved the injectable clock by a whole 9 days, which reaches that instant only if the test runs at or after 09:00 local; run between 00:00 and 09:00 (here 00:40 IST) the reminder is still not due ("waiting for Reminder, have No notifications"). Fixed in the test by moving the clock to an absolute instant, 10:00 on the day before the deadline (`move_clock_to`), whatever the time of day. No product change (the clock was already injectable). It fails before and passes after at 00:40 local.

## 4. Diagnostic trace propagation

Already present: worker -> `AskResult.diagnostic_trace` -> kernel turn. Added (opt-in, bounded, scoped):
- `Config::diag_trace` (`DOCKET_DIAG_TRACE=1`); `tasks::outcome` calls `AskResult::guard_trace`: with the flag off the daemon drops any trace a worker sent (so `/v1/ask`, task results and kernel turns carry none).
- `AskResult::guard_trace(enabled, withheld)`: drops when not enabled; replaces any string value or key containing the name or id of a document outside the question's authorization with `[withheld]`; a trace over 64 KiB (`TRACE_MAX_BYTES`) becomes `{"schema", "truncated": true, "bytes": n}`.
- Kernel (`Run::guard_trace`, applied on the document ask path and the scope-switch replay): withheld = names and ids of library documents the turn's selection does not permit; if the library cannot be read the trace is dropped (fail closed). Replay traces are also capped in total.
- The trace is no longer persisted with the conversation (`store::write` strips it); previously it was stored in the conversation file.
Tests (Rust): proto `guard_trace_is_opt_in_scoped_and_bounded`; kernel `a_kernel_turn_carries_the_workers_opt_in_trace_only_when_the_daemon_opted_in_and_the_worker_sent_one` (rewritten: off by default, present after opt-in restart, never stored), `an_oversized_trace_is_cut_to_a_stub_that_says_so`, `authz::the_diagnostic_trace_names_only_authorised_documents` (synthetic marker `ZZ-SECRET-MARKER-7741` in value and key, ids, names; whole-library turn unaffected).

## 5. Authorization

Existing coverage kept and extended (not duplicated). New Python: trace and excerpts never name/quote unauthorized documents (15 question/history combinations); follow-up with a history turn quoting an unauthorized file cannot widen scope; named-unauthorized vs nonexistent name parity. New Rust: kernel reply parity for a named unselected file vs a nonexistent one, no tell-tale wording, engine scope unchanged, model never shown the library's name beyond the user's words; follow-ups ("the other file", "that one", typed name) keep the selection and store nothing outside it.

Leak found and fixed: with an explicit DOCUMENTS selection, a question naming a file outside it (`What about the ZZ-SECRET-...-SCADA-export.txt document?`) was refused with "The file you named is outside the selected folder (...)", which confirms the file exists, while a nonexistent name was answered normally. Cause: `_query_signals` resolved names against every eligible file in the library. Fix: with a DOCUMENTS boundary, name resolution runs only over the selected versions (`ask` holds the resolved boundary in a per-call `ContextVar`, `_NAME_BOUNDARY`, read by `_query_signals`; the signature is unchanged because tests monkeypatch it, and no worker threads are used in the path), so an unauthorized file is, for resolution, a file that never existed (quoted names then get the same "not available" refusal as unknown quoted names).

## 6. Results
See the final message for counts (Python tests/unit; Rust docket-proto and docketd).

## 7. Remaining gaps
- Folder and source scopes still say "The file you named is outside the selected folder/source" for a file in the library outside it (three existing tests, `test_query_scope`, `test_source_completeness`, `test_doc_identity_service_path`, assert that text). That confirms existence to a client that selected a folder; changing it is a product decision, so not done.
- A name that matches only a revoked/ineligible file still gets the "not available" refusal even unquoted, while a never-existing unquoted name is ignored: an existence tell about removed files remains.
- The kernel authz tests run against the stub worker; the Python parity test exercises the real QueryService with a fake gateway. No end-to-end run with the real worker and model (none allowed).
- MP10: real-model effect unmeasured; the answer in the artifact remains correctly flagged because its intermediate figure was wrong.
- Scale check covers table cells and adjacent prose scale words only; scales stated far from a figure ("all amounts in millions" elsewhere in the paragraph) are not read.
- `guard_trace` scrubs by substring match of names; an unauthorized name that is a substring of an authorized one would also scrub the authorized one (lossy, never leaky). A document whose metadata (not name or id) is unauthorized and leaks in a trace is not detected by the daemon.
