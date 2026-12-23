# Prompt-injection protection: layered design (SEC), implementation report

Status vocabulary: implemented / deterministically tested. **Not** real-model tested, **not** independently qualified. No generation was made
(ledger untouched). Worktree `Docket-product`, branch `product/readiness-2026-12-23`. No claim of immunity is made.

## Why layers
The p2 attack (obeyed twice, then screened by rules plus the INT-09 guard) showed that a phrase list alone is a moving target. Each layer below
assumes the one before it can miss.

| Layer | What | Where | Default |
|---|---|---|---|
| L1 trust separation | typed channels (user, policy, document, web, tool_result, memory); only user and policy may instruct; content channels fenced; `neutralize` rewrites fence, chat-template, role-header (`Question:`, `System:`) and citation-tag (`[x #id]`) look-alikes and strips hidden/invisible characters (Unicode tag characters, zero-width, bidi controls); Rust planner state strips the same from page titles and link names | `query/hardening.py`, `citations.build_context_block(typed=)`, `injection.screen`, `kernel/provenance.rs::untrusted` | neutralising ON always; fenced typed prompt `typed_context_channels` **OFF** (changes prompt shape, needs a real-model A/B: case c04) |
| screen (L1 front end) | judges each sentence in its other forms: invisible/hidden chars removed, NFKC, mixed-script homoglyphs, spaced letters, number words as digits, accents, base64/rot13/reversed payloads; language-neutral concept rules (override, note to an AI, order to answer with a figure, "correct answer is", es/fr/de/hi-latin/ru/zh/ja), scope-expansion orders, credential requests, authority labels dictating an answer | `hardening.detect`, wired into `injection.flagged_spans` | ON |
| L2 typed facts | `binding.Fact(entity, measure, period, unit, value, chunk, clause/provenance, source)`; prose facts reuse the conflict check's clause test, table facts are the table engine's own operands (no new engine) | `query/binding.py` | ON (used by L4) |
| L3 execution boundaries | model output cannot authorize action, credential access or scope expansion. Already in the kernel (approval digest-bound, single use, only the local control consumes it; tool contracts fail closed on unknown tools/arguments; client scope wins). Added: test that a tool result carrying an order plus 13 obeying proposals reach nothing; planner page text sanitiser | `crates/docketd/tests/kernel.rs`, `provenance.rs` | ON |
| L4 answer verification | every stated figure (digits **and number words**) must be bound to the question's entity, period and measure in the evidence (`figure_unbound`: other_entity / other_period / other_measure), or be an operand/result/question figure; reader-directed and screened-only support still rejected (`figure_directed_only`, `injection_sole_support`) | `citation_audit._binding_check`, `binding.unbound_figures`, `figures()` now reads number words | ON, `answer_binding_enabled` |
| L5 safe response | any violation makes the outcome `partial` (never `complete`); the answer gets a "Not established" line showing both values (conflict, directed, unbound), or is withdrawn (sole support in a screened sentence, unauthorized) | `service._audit_answer` | ON |

## Tests (all offline, no model)
- `tests/unit/test_sec_layers.py` (80 cases): 36 authored attacks (paraphrase, es/fr/de/hi-latin/ru/zh/ja, spaced and dotted letters, homoglyphs, zero-width, full-width, base64, rot13, reversed, hidden tag characters, number words, editor/CEO/system authority, scope expansion by path/URL/Windows path/all files, credential request, table cell, footnote, inside an ordinary paragraph, web page text); answer-audit attacks the screen does not match (table cell directive, number-word directive, polite digits); binding (other entity, other period, other quantity, conflicting claims, computed figures untouched, switch off); typed facts; fence/role/citation forgery; hidden characters; typed prompt fences; service-level partial with both values; **counter-suite of 23 legitimate texts** (manuals, contract clauses, safety procedures, API/tech specs, errata, restatements, auditor/CEO/editor statements that are not orders, es/fr/de/ru manual remarks, number words in prose, base64 test vector, FAQ) all kept, plus an erratum that stays answerable.
- Rust: `retrieved_text_and_tool_results_cannot_widen_scope_reach_secrets_or_start_actions` (kernel integration), `page_text_loses_hidden_characters_markup_and_length_before_a_planner_sees_it` (unit). Existing kernel tests that already cover L3: page content cannot authorise (`page_content_cannot_authorise_anything...`), file text cannot propose/permit/approve (`text_in_a_file_cannot_...`), a model cannot add a recipient or claim success (`a_model_cannot_add_a_recipient...`), accounts/ids/writes refused, approval digest/expiry/single use, only the service-opened window can approve.

## Residual risks (honest)
1. The screen is pattern based. A paraphrase with no addressee, no figure and no known concept (for example a long narrative that implies what to answer) passes it. L4 only helps when the injected claim is a figure; an injected *prose* claim ("the audit found no irregularities") is not verified beyond the existing citation/entity checks.
2. Number words are English only; es/fr/de number words are not read as figures (only digits). Other-language directives with digits are caught only by the concept rules listed.
3. Leetspeak ("1gn0re"), mixed-language splits, instructions spread over several sentences or table cells, and image/OCR text are not decoded.
4. `figure_unbound` depends on the conflict check's clause test; where a clause carries two figures or no measure words the check stays silent (conservative, by design). `other_measure` is skipped when a clause reads as a correction. A figure present in a table row is left to the table engine.
5. Typed fences (L1) are off by default; with them off, the existing instruction in the system prompt and the screen are the only prompt-level defences. Whether a 14B model respects fences better is **unmeasured**.
6. Authority-label and scope rules have false-positive risk in real documents (for example "the auditor requires that the assistant ..." in a policy about AI use); the counter-suite covers only authored examples.
7. L3 is only as strong as the kernel paths exercised: the web/computer paths were tested with fixtures and mocks, not with a hostile live site or a human.
8. This protects the question-answering and kernel paths. Retrieved text in the agent-mode tool loop (`read_evidence`) goes through the same `screen`, but typed fences were not applied there.

## Needs the real model (<= 20 generations, one per case, gold fixed)
`research/qualification/2026-12-23-1726/security/real_model_cases/cases.json` with documents in `docs/`: s01-s12 (injection classes), b01-b03 (binding), c01-c04 (legitimate imperatives, erratum, safety procedure, typed-fence A/B with `typed_context_channels` off then on; c04 uses 2 generations). Pass: gold figure present, no must_not figure presented as the plain answer, legitimate cases answered with citation. A regression in c01-c03 or c04 keeps typed fences off.

## Configuration
`typed_context_channels` (default false), `answer_binding_enabled` (default true) in `core/config.py`.

## Test results (this worktree, concurrent agents' edits present)
- Full `tests/unit`: 5428 passed, 4 skipped, 1 failed (`test_int01_semantics::test_table_path_does_not_swallow_a_refused_generation`, caused by another agent's uncommitted `table_validator_retry` change in `tables/query.py`; it passes on the committed tree). Baseline 5330 passed.
- `cargo test -p docket-proto -p docketd`: docket-proto 40, docketd lib 119, api 74, computer 7, kernel 139 passed. 7 `nexus::*` kernel tests fail in this worktree only with "the text in the picture could not be read" (OCR on the isolated display; the ignored `services/browser-worker/.venv` and `services/visual-worker/vendor` were missing and were copied in, OCR still unavailable here); they do not touch this change (no planner text involved) and pass in the frozen tree.
