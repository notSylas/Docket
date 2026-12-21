# 48 - H1 review, typed planner contract (H2-A), grounding and units

Start HEAD `6f00ce9`. Code `1949270`, harness and results `cf4d754`. Every new behaviour is a flag and **off by default**: `planner_typed_schema`, `planner_source_grounding`, `table_unit_suffixes` (H1's four stay off too). Scratch libraries only (`work2` existing import, `work3` section-evidence import). 15 of 16 generative calls used (`results/budget_h2a.json`). AI-prepared evidence on the already-exposed 23 questions, one sample per question: not held-out, not human-verified, no production-readiness or 95% claim. No new held-out set consumed.

## 1. Independent H1 assessment

**Path checked.** `TableQuery.run` → planner call → `parse_plan` / `normalize_plan` / `check_plan` / `check_only_table` → `TableEngine.execute` → `check_result`, wired in `services/query/service.py` behind the H1 flags. H1's section hierarchy, repeated-label view and unit lineage are real in that path: replaying the **same recorded plans** through the H1 pipeline changes only f22 (guard refusal → correct 312801) and the units; the other changes need a different planner output.

**Exact comparison conditions** (`live_h1.jsonl`, `probe_live.jsonl`): 12 compared cases, 16 calls = 8 diagnostic cases in the R3 view + 4 controls in both views (8). The baseline for the 8 diagnostic cases was **reused** from the doc-46 run (recorded planner output, replayed, not regenerated); only the controls' R0 arm was newly generated. One sample per question.

**Problems found in H1's own evaluation:**
1. The harness built `TableQuery` without the production recovery settings (`wide_superlatives`, `refuse_unmatched_filters`, `numeric_contract`; production default `spreadsheet_recovery_enabled=True` sets all three). I re-ran H1's recorded plans under the production-equivalent configuration: baseline **5/12 exact answers**, H1 **9/12**. The H1 figures stand.
2. Attribution: f22 and units are deterministic pipeline effects. f05 and f06 need the planner to see the section path (a changed planner output, enabled by the representation). **f08 stays unattributed**: the old plan with the reversed direction is still refused by the new pipeline; the later correct plan came from a changed prompt.
3. "Reads outside scope: 0" was inferred from refusing an excluded scope. It is now measured by spying on every reader and caption read: **0 reads outside the authorized version in all runs** below.
4. Observation, not a leak: `TableEngine._unit_of` reads the caption with `{ctx.version_id}` as its own allowed set. It is reached only after `execute` has filtered by the caller's scope, so nothing outside scope is read; passing the caller's set down would be safer (not changed).

## 2. Root cause of f02, f09, f12 (verified)

Prompt → `_plan_schema` (sent as Ollama `format`) → raw → `json.loads` → `parse_plan` (strict pydantic discriminated union, `extra=forbid`) → check → execute.

- Ollama **does** enforce the submitted schema; the outputs were exactly what the schema allowed. The schema was one flat object whose only required field is `operation`; `filters`, `columns`, `column`, `left`, `right` were optional on **every** operation. The execution model gives each operation its own fields, so a grammar-valid object could be an invalid plan: f02 `max` with `left`, f09 `sum` with `left` and `right`, f12 `sum` with filters inside `left`. The prompt examples match the execution model; nothing is lost in deserialization; `normalize_plan` does not touch them. The two representations were maintained separately and had drifted.
- **Fix** (`tables/plan_schema.py`): the planner schema is compiled from the execution models' own JSON schema: one `oneOf` branch per operation, `operation` written first, references inlined, optional fields not required, a filter is `value` (every operator but `in`) or `values` (`in`; not offered to lookup or the sides of a difference), `row_ids` not offered, `table` limited to the labels offered, plus the `none` branch. No plan is altered after generation.
- **Installed Ollama 0.32.15 enforces it:** one adversarial call told the model to put the filters inside `left` for a sum and produced a valid sum with no `left`; all 14 live outputs validate under the schema and the parser. Conformance tests pin schema ⇔ parser on valid, invalid and all recorded outputs (the parser's own rules for "at most one `in`" and distinct values stay with the parser).
- Schema validity is not semantic correctness: a wrong measure, or two right rows subtracted the wrong way round, passes both (tested). f04 below is such a case.

## 3. Lexical validation (f02, f04, f16)

| Case | Refusal | Verdict | Action |
|---|---|---|---|
| f02 "longest average stay" | "the question asks for an average" on `max` over `avg_stay_days` | **Mismatch of evidence and rule**: the stored column is itself the average the question names. | Flag-gated rule: the question's word after "average" is a word of a measure column whose own name says average/avg/mean, and the operation is not a sum. A column not named so, or `sum`, is still refused (tests). |
| f04 "Riverside oncology ward" | filter value `Riverside Hospital` not in the question | **Mismatch**: the omitted word is carried by every value of the column and the named part picks exactly one value. | Flag-gated: shared type words only; ambiguity or non-shared words still refused (tests). **After this, f04 is still refused, correctly**: the planner computed a difference between Mar 2025 and Feb 2025 instead of reading the stored change column ("Feb 2025" is not in the question). A semantic planner error caught by the existing check. |
| f16 "top maths score" | "does not ask for the highest value" | **Vocabulary gap**, no source evidence to resolve it. | Left unchanged (no keyword patch, and "top" is ambiguous with "top 5"). Product decision. |

No threshold lowered and no safeguard removed; both rules add acceptance only with source evidence.

## 4. Units

`pct` and `_g`: a snake_case suffix is read only when the **same table states its other units the same way** (`flipper_length_mm`, `avg_stay_days`), recorded with its source text. f04 now `%` and f18 `g`, both with the originating column and rule; a lone suffix in a table with no such convention stays unknown (tests). The 8 questions with no stated unit stay `not_stated`. Result unit correct on the 23 oracles: 20/21 → 21/21 of those that execute (f18, f19 refuse on a blank cell, legitimately). Unit, scale and number format are kept separate in the representation.

## 5. Controlled evaluation (12 compared cases; production-equivalent configuration)

| Variant | Structure valid | Semantic correct | Exact answer | False refusal | Confident wrong | Provenance | Reads outside scope |
|---|---|---|---|---|---|---|---|
| V0 H1 off (recorded plans, replay) | 9 | 6 | 5 | 7 | 0 | 5 | 0 |
| V1 H1 only (recorded plans, replay) | 9 | 9 | 9 | 3 | 0 | 9 | 0 |
| V2 H1 + typed schema (**12 live calls**) | **12** | 12 | 11 | 1 | 0 | 11 | 0 |
| V3 V2 + grounding rules + unit suffixes (replay of V2 plans, 0 calls) | 12 | 12 | **12** | 0 | 0 | 12 | 0 |

V2: f09 and f12 now structurally valid and exact; f02 structurally valid and semantically right but refused by the "average" rule; V3 answers it (8.0 days). Extra cases: f04 (live, valid structure, wrong semantics, refused), f16 (right plan, refused on "top"). Latency of the table path including the model call: V2 median 1.4 s, max 4.5 s over 14 calls; the deterministic pipeline adds well under 0.1 s.

**Caveats.** n=1 per question; V3 is a replay of V2's outputs, so its generation was not re-sampled; the f02 and f04 rules were designed after seeing these exposed cases (tested with negatives, but not evidenced on unseen data); the effect of the typed schema on questions beyond these 12 is unknown; f04 and f16 are not an unbiased sample.

## 6. Tests and the failing tests

- New: `test_plan_schema.py` (29), `test_h2a_grounding.py` (14). Table, plan, query, unit, spreadsheet and H1 tests: 538 passed on the current tree.
- Full unit run on the HEAD before the H2-A code (`6f00ce9`): **4 failed, 4050 passed, 1 skipped**. The four: `test_citation_grants::test_ask_attaches_grants_for_in_scope_only`, `test_evidence_completeness::test_bridge_completes_cut_sentence_forward_and_back`, and two in `test_scale_step1a`. A `git archive` export of the pre-H1 commit `fb767f8` (`backend/`, scratch) reproduces **each of the four failing with the same errors** (scope placeholder lacking `.kind`; bridging failure; missing `_SCOPE_PREFILTER_MAX` and `_SpyTable.schema`). They are therefore pre-existing, now with evidence, but not fixed here. The earlier report's "five" was a miscount. A full suite on the export could not run (three test modules need data outside `backend/`).
- Final full unit run on the current tree (with H2-A): **4 failed, 4093 passed, 1 skipped**; the same four tests, no new failure.

## 7. Recommendation

Keep all flags off by default and freeze an integrated candidate with V3's four flags (`planner_typed_schema`, `planner_source_grounding`, `table_unit_suffixes` on top of H1's four) for a **new unexposed qualification set**, scored by semantic and exact correctness, with confident-wrong and reads-outside-scope as hard gates. The typed schema is the best-supported change (structural failures 3 → 0 live); the two grounding rules are the least supported (designed on exposed cases) and should be judged on the new set separately. Open decisions: "top" as a superlative (f16), and whether a partial result on blank cells (f18, f19) is wanted; neither was changed. H2 was not started.
