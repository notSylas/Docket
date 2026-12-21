# 29 - E6.1: context-aware adaptive intelligence (measurement and design)

Branch `feat/scheduler-e6-1` (from `feat/model-inference-e6` 0bad474), commit `0821c09` (harness only: `evals/e6_1_scheduler/{sim,switching,switching_embed}.py`, no data). No production code, default or config changed. Raw logs: `local-archive/e6-1-scheduler-2026-12-02/` (git-excluded). Nothing is left loaded.

Labels: **MEASURED** = recorded by Ollama or the harness; **SIMULATED** = computed offline from measured numbers; **HYPOTHETICAL** = reasoned, not run.

## 0. Limits that govern every conclusion

- Correctness labels are the assistant's (not an independent grader), single or double runs, temperature 0.6 on answers. Per-question labels were not stored machine-readably in E6, so I re-read each recorded answer against the reference; the totals match doc 28 (qwen on 11/12, think off 10/12, qwen3:30b 10/12, gemma 11/12).
- N = 12 answer questions + 8 deterministic table questions. Only ONE question (a01) separates any two strategies on accuracy. The set is extractive clause lookup; it contains no summarization, no negation/relationship question, one multi-condition clause. It cannot show where a thinking model beats a non-thinking one.
- Any routing rule I write now has seen this matrix; results are optimistic. I mark rules "fixed before" (written from doc 28 aggregates only) versus "tuned".
- Loads are warm-page-cache loads (caches not dropped); a cold-disk load would be slower. No extra answer generation was run (0 of the 12 allowed).

## 1. Capability profiles (MEASURED data, assistant-graded)

Strategies: (a) deterministic execution (E3 table engine; still needs one short plan call, ~1 s), (b) gemma3:12b, (c) qwen3:14b think off, (d) qwen3:14b think on. qwen3:30b is shown for reference only (does not co-reside).

Codes: C correct, P partial (omits a required qualifier), R evidence lacked the answer (retrieval failure), u = unsupported claim recorded.

| Q | Category | (b) gemma run1/run2 | (c) qwen off | (d) qwen on run1/run2 | qwen3:30b |
|---|---|---|---|---|---|
| a01 | conditions & exceptions (ERISA) | C / C | **P** (exception omitted) | C / C | **P** |
| a07 | conditions & exceptions (renewal) | C / C | C | C / C | C |
| a06 | direct extraction | C / C | C | C / C | C |
| x01 | direct extraction (clause read-back) | C / C | C | C / C | C |
| a02 | names/dates/numbers | C / C | C | C / C | C |
| x02 | names/dates/numbers | C / C | C | C / C | C |
| r09 | names/dates/numbers (PDF table, text fallback) | C / C | C | C / C | C |
| b01 | multi-document comparison | C / C | C | C / C | C |
| b03 | multi-document comparison | C / C | C | C / C | C (u, borderline inference) |
| b05 | multi-document comparison | C / C | C | C(u) / C | C |
| b04 | multi-document comparison | **R** / R | R | R(u) / R | R |
| abs1 | correct abstention | C / C | C | C / C | C |
| s01 s02 s03 s06 s10 s11 r07 r08 | structured operation (calc, lookup, list, refusal) | (a) deterministic: 8/8 correct (s11 = correct refusal, empty is not zero) | | | |
| summarization; negation/relationships | not covered by any question | - | - | - | - |

Per category (MEASURED, N tiny): direct extraction 2/2 for every strategy; names/dates/numbers 3/3 all; conditions & exceptions gemma 2/2, qwen-on 2/2, qwen-off 1/2; multi-document (excluding b04) 3/3 all; abstention 1/1 all. Totals /12: gemma 11/11, qwen-on 11/11, qwen-off 10, qwen3:30b 10; unsupported claims: qwen-on 2 in run 1, 0 in run 2, others 0 (30b: one borderline).

Plan-proposal task (10 prompts, short JSON, think off): qwen3:14b 10/10; gemma3:12b 9/10 in both runs (s10 "List the SKUs in warehouse Delta with On hand under 15" planned as `lookup` instead of `filter`). Plan calls cost 0.5-2.2 s for every model (gemma ~0.1-0.3 s slower).

Classification of the 12 answer questions: all strategies correct 10 (a02 a06 a07 b01 b03 b05 x01 x02 r09 abs1; "faster equals slower": the fast strategy gives the same answer in 3-4 s versus ~10 s); only-one-strategy correct 0 (a01 is right for gemma and qwen-on, wrong for qwen-off and 30b); none correct 1 (b04).

Retrieval versus reasoning: b04 is a **retrieval failure** (Fonterra clause not in the 12 retrieved chunks; E1 cannot map the party name to the file; asked alone it ranks 10th and every model answers correctly). All models that answered it presented the effective date as the term or omitted it instead of saying the term was not in the evidence. Reasoning failures on the set: only a01 (think-off and 30b drop an exception). No model-reasoning failure was found that another model fixed.

### Oracle bound (SIMULATED from MEASURED, non-achievable: it knows the labels and ignores switching)

Best correct strategy per question, cheapest-correct for latency: 19/20 correct (only b04 fails), total latency 55 s over the 20-request dev sequence. Reference totals over the same sequence: qwen-on 148.6 s (19/20), qwen-off 57.3 s (18/20), gemma 58.6 s (18/20, because of the s10 plan). So the oracle has zero accuracy headroom over fixed qwen-on and only ~2 s over qwen-off/gemma. All the latency headroom is "do not think when not needed", which any fast strategy already captures. On this data complementarity between models is not demonstrated.

## 2. Switching and residency economics (MEASURED; Ollama 0.32.15, RX 9070 XT; prompt shapes of captured a07/a06/a02, num_predict 24-64)

| Event | load_duration | prompt_eval | eval | wall | peak VRAM |
|---|---|---|---|---|---|
| gemma cold load, 2.5k-token prompt | 1.57-1.74 s | 1.14 s | 0.42 s (24 tok) | 3.2-3.3 s | 10.15 GiB |
| qwen cold load, same prompt | 1.45 s | 1.23 s | 0.47 s | 3.2 s | 10.9 GiB |
| resident reuse, identical prompt | 0 | 0.02-0.09 s | same | 0.5 s | same |
| resident reuse, different document (3.5k tokens) | 0 | gemma 1.74 s / qwen 1.52 s | same | 2.1-2.4 s | same |
| qwen think off -> on and on -> off, same model | 0 | 0.04-0.05 s (prefix reused across the toggle) | - | no model cost | 10.9 GiB |
| switch gemma<->qwen, source model alone resident (A) | 1.8-1.95 s | 1.7 s (new prompt) | 0.5 s | 4.1 s | 10.9 GiB (never both) |
| switch with embedding model also resident, Ollama default (B) | **6.9-7.0 s** | 1.7 s | 0.5 s | 9.1 s | 12.6-13.4 GiB |
| same, but the app first unloads the source model (`keep_alive` 0, 0.02-0.05 s) (C) | 1.64-1.80 s (5 of 6), 6.58 s (1 of 6) | 1.7 s | 0.5 s | 3.9 s (8.7 s once) | 13.4 GiB |
| embedding model load / warm call | 0.53-0.78 s / 0.015 s | | | | +2.2 GiB resident |

Findings. (1) Both generation models never co-reside: with 16 GB, Ollama evicts the old one (`ollama ps` shows only the target; 7.8 + 9.7 GiB does not fit). Config unchanged, `OLLAMA_MAX_LOADED_MODELS` not set or tested higher. (2) In the production steady state (generation + embedding resident, ~13.4 GiB peak) a plain switch costs ~7.0 s of load AND evicts the embedding model (next query pays 0.53 s to reload): ~7.5 s. (3) Unloading the old generation model explicitly first brought it to ~1.8 s in 5 of 6 trials; one trial still took 6.6 s, so this must be verified in implementation, not assumed. (4) Think on/off is free (no reload, KV prefix reused). (5) Prefix reuse helps only for identical contexts.

Break-even (SIMULATED arithmetic on MEASURED numbers). With c = switch cost and d = latency saved per request by the target strategy over staying: switch-and-stay pays off after k >= c/d requests; one isolated request that must return costs 2c, so it pays only if d > 2c. Measured d: qwen think-on to gemma ~6.4 s (median 10.1-10.8 vs 3.7 s); qwen think-off to gemma ~0 s. So: c = 1.8 s: worth it even for one-off requests when leaving qwen-on (d 6.4 > 1.8; round trip needs 3.6); c = 7.5 s: a single request is not worth it (6.4 < 7.5), a run of 2 or more is. Switching between gemma and qwen think-off never pays (d ~ 0). The cheapest "switch" is qwen think on to off.

## 3. Docket Intelligence Scheduler (design; HYPOTHETICAL, not implemented, nothing in src)

A pure CPU function after E5 route planning and coverage, before generation. It selects a strategy; it never retrieves, never authorizes, never rewrites the answer.

```
inputs
  Q  : route (E5 RoutePlan.route), n_documents (len(plan.documents)), clauses/titles/identifiers present,
       table_op (route == table), calc_or_compare, history_present, text-derived cues (computable from question text)
  E  : Coverage (all required items found?), n_passages, total_context_tokens, structured_evidence_available,
       gap_unresolved_names (route == text and question names >= 2 documents)
  X  : resident_model (poll /api/ps; None if nothing), switch_cost[(from,to)] (measured table, default per section 2),
       VRAM headroom, profile table P

profile P[(model_id, think)][class] = {n, n_correct, n_unsupported, n_incomplete, median_latency_s, qualified}
  class in {table_plan, direct_extraction, names_dates_numbers, conditions_exceptions, multi_document,
            summarization, negation_relationships, abstention}
  qualified = n >= N_MIN and n_incorrect == 0 and n_unsupported == 0 and n_incomplete == 0
  (N_MIN configured; <= 0.1 failure rate at ~95% needs n ~ 30 by the rule of three; N_MIN is a policy value, not 7)

decide(Q, E, X):
  1  if Q.route requires authorization refusal / terminal limitation / identity refusal: return TERMINAL (existing behaviour)
  2  if Q.table_op:                                   -> strategy DETERMINISTIC (E3)
        plan_model = resident if P[resident]["table_plan"].qualified else default_model  (plan is ~1 s: never switch for a plan)
        on E3 limitation -> existing terminal refusal, or the existing text fallback (fell_back_from) which re-enters decide() as text
  3  if E.gap_unresolved_names or not E.coverage.complete after the one targeted retry:
        -> EVIDENCE_RECOVERY (authorized, existing one retry) else ABSTAIN_PARTIAL ("not found in the evidence" for the missing item)
        NEVER a model change: a different model cannot read a clause that was not retrieved.
  4  cls = class_of(Q, E)    # direct_extraction | names_dates_numbers | conditions_exceptions | multi_document | other (default)
  5  candidates = [m for m in P if P[m][cls].qualified]            # unqualified or unknown class -> default_model (think on)
     if candidates is empty: return default_model(think on)
  6  cost(m) = P[m][cls].median_latency_s + (0 if m.model == resident else switch_cost[(resident, m.model)])
     (think on/off toggles are free; keep prefix order)
  7  choose argmin cost over candidates; tie -> resident model; tie -> higher qualified n.
     residency hysteresis: leave the resident model only if the saving on this request exceeds the switch cost, or the
     last H requests were already of the other kind. Never keep two generation models resident.
  8  generation runs once. Citation validation, row checks, scope are unchanged downstream.
     Escalation: only on a validated, mechanical failure (citation validation failed / empty answer), at most one retry,
     with the default model; never on model self-confidence or an E4 verdict.
  9  record {route, class, candidates, chosen, resident_before, switch_paid, reason} in QueryResult.unified for audit.
```

Switch-cost handling in implementation (HYPOTHETICAL until built): explicitly unload the old generation model before requesting the new one and wait for it to disappear from `/api/ps` (section 2, C), keep the embedding resident; measure the 1-of-6 slow case.

Capability-profile schema (JSON/TOML configurable; new models are added by one entry, no code):
`{ "model_id": "gemma3:12b", "think": null, "vram_gib": 10.2, "supports_think_toggle": false, "load_s": 1.7, "classes": { "<class>": { "n": 7, "correct": 7, "unsupported": 0, "incomplete": 0, "median_latency_s": 3.4, "qualified": false, "evidence": "e6-1 gemma runs, assistant grader" } }, "plan": { "n": 10, "correct": 9 } }` plus global `default_model`, `n_min`, `switch_cost_s` per direction, `hysteresis`, and a `max_resident_generation_models: 1` invariant.

## 4. Offline simulation (SIMULATED from MEASURED latencies, labels from section 1)

Workload: the 20 recorded requests (12 answer + 8 deterministic table) in E5 smoke order ("dev order") and 500 seeded random orders ("mixed"); start state empty; first load excluded; plan calls included (r09 plans then falls back to text). Latency = resident-model time from Ollama timings + c per switch; c = 1.8 (explicit unload) and 7.5 (Ollama default with embedding resident). Run A pairs qwen-on run1 with gemma run1; run B uses run 2 for both. Features come only from question text and the E5 route (counts of "Agreement" mentions, route text with two named documents = unresolved names, list-shaped regex).

Rules **fixed before the per-question matrix** (R0, from doc 28 aggregates only): table op -> deterministic; one-document question -> gemma; two or more documents or unresolved names -> qwen think-on. Residency-aware variant (R0r): when qwen is resident, use qwen think-on for a one-document question unless the saving exceeds c; reuse gemma for plans unless the question is list-shaped (that last clause is **tuned** on s10).

| Policy (run A; run B identical except unsupported claims and latency) | Fully correct /20 | Unsupported | Plan wrong | Switches dev / mixed(c=1.8) / mixed(c=7.5) | Latency dev order c=1.8 | c=7.5 | Mixed mean c=1.8 / c=7.5 |
|---|---|---|---|---|---|---|---|
| Qwen-only think-on | 19 | 2 (run B 0) | 0 | 0 | 148.6 s | 148.6 s | 148.6 / 148.6 s |
| Qwen-only think-off | 18 | 0 | 0 | 0 | 57.3 s | 57.3 s | 57.3 / 57.3 s |
| Gemma-only | 18 (s10 plan) | 0 | 1 | 0 | 58.6 s | 58.6 s | 58.6 / 58.6 s |
| Context-aware R0 | 19 | 2 (run B 0) | 0 | 2 / 10.4 / 10.4 | 99.7 s | 111.1 s | 114.8 / 174.0 s |
| Context-aware + residency R0r | 19 | 2 (run B 0) | 0 | 2 / 7.1 / 0.4 (dev 1 at c=7.5) | 99.7 s | 131.2 s | 109.2 / 146.4 s |
| Oracle (non-achievable) | 19 | - | 0 | ignores switching | 55.0 s | - | - |

All policies: 0 incorrect refusals, abstention correct; completeness over the 12 answers: qwen-on 0.917, qwen-off 0.875, gemma 0.917, R0 0.917. b04 fails everywhere; R0 routes it to qwen-on, which does not fix it. "Routing mistakes" (chosen strategy worse than the best available) are 0 for R0, which is trivial on this data because no question has a wrong-model failure that routing could avoid.

What the simulation says, honestly: (1) on this set the best correct policy per unit of latency is a single fast model (gemma, or think-off with the a01 caveat): same accuracy as qwen-on at ~40% of the latency, no switching. (2) Context-aware two-model routing only adds switch cost (up to 174 s at c = 7.5, worse than qwen-on) because its slow branch (qwen-on for multi-document) has no demonstrated accuracy advantage here. (3) Residency awareness reduces switches 10.4 to 0.4 at c = 7.5 and ends near qwen-on latency, i.e. it stays on the slow resident model. (4) A rule-based layer is sufficient: the routing decision depends on a handful of binary features; the profile table is the real artifact. (5) A learned classifier is **not justified** and cannot be trained from this data: accuracy differs between strategies on exactly one question; a leave-one-out check of a data-driven "cheapest strategy with zero failures among class peers" rule picks gemma for every class and, for a01, picks think-off because latency ties break randomly (3.7 s vs 3.8 s), failing on the held-out question (10/11). Latency, not accuracy, drives every choice, and a threshold table is enough.

Overfitting note: R0 happens to equal the oracle on correctness only because gemma is right on every question qwen-on is; had a01 been the only multi-doc question, or had one hard question existed, the result could not have been predicted from this set.

## 5. Recommendation

Recommended initial routing policy (accuracy first):
1. Deterministic table route when E5 selects it (8/8 here), plan call by the resident model if qualified else qwen3:14b think off.
2. Missing or unresolved evidence (b04 class: route text with two named documents, or incomplete coverage after the one retry): authorized recovery or an explicit "not found in the evidence" for the missing item; never a model switch.
3. Everything else: qwen3:14b think-on (current default, only fully qualified strategy), no model switching. Do not enable the fast branch yet.
4. Ship the profile table with gemma3:12b and qwen think-off entered as **unqualified** (n = 7 one-document, 0 failures, but a failure rate up to ~35% cannot be excluded, and summarization/negation/conditions are untested). Promote an entry only after a larger independent set (E7) reaches N_MIN with zero failures in that class.
5. After qualification, expected benefit (SIMULATED): removing think-on for qualified one-document classes saves ~6-7 s per request; qwen think off is the cheapest lever (no switching) but lost the a01 exception, so it needs its own qualification per class (exception-bearing clauses stay on think-on).

**Decision.** GO for implementing the scheduler decision layer in **shadow/log-only mode with one resident model** (steps 1-3: deterministic route, evidence-gap handling, profile table, audit record). NO-GO for enabling cross-model switching or any fast-branch routing by default. Conditions to lift the NO-GO: (a) an independent, larger, harder qualification set including summarization, negation and multi-condition clauses; (b) an implementation that reliably unloads the old model first and reproduces the ~1.8 s switch (6.6 s seen once) with the embedding model resident, or accepts 7.5 s; (c) per-class profiles with N >= N_MIN and zero failures; (d) a pre-generation guard for the b04 retrieval failure class, since no model choice fixes it.

## Caveats

Assistant grader; N = 12 + 8; single or double runs; rules tuned on the same data are optimistic; warm page cache (cold-disk loads not measured); only two switch directions and three prompt shapes; switch cost with Ollama default depends on the embedding model being resident; idle >5 min unloads models (`keep_alive` unset) and adds a load that the simulation ignores; qwen3:30b co-residency not tested; gemma tested only through its plain chat template (no thinking).
