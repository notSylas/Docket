# 32 - E7b: end-to-end accuracy and latency qualification (results)

All reference answers in this benchmark are AI-prepared; all grades below are AI-generated (blind-sheet grading by the same AI family that prepared the harness) and NOT independently validated by a human. Single run, one execution per question per arm, temperature 0.6. Evaluation only: no code, config or benchmark file was changed. Raw data: `local-archive/e7-qualification-runs/e7b-2026-12-02/` (git-excluded): `raw.jsonl`, `grade_prep.jsonl`, `graded_final.json`, `blind_key.json` (key kept separate), `metrics_output.txt`, `failure_causes.txt`, `verification.txt`, `import.log`, `run1.log`.

## 0. Run integrity

| Item | Result |
|---|---|
| Code / candidate | branch feat/e7a-qualification-prep @ 23fb596 (candidate code commit be9818b); spec content hash 9c06e133...b394b9da |
| `harness.py verify-spec` | OK (all 20 document SHA-256 and all passages re-found) |
| `candidate.py verify` | "candidate OK", no stray overrides. Effective: unified_engine_enabled=true, table_query_enabled=true, structured_evidence=true, coverage_guard_enabled=false, claim_verification_* false, qwen3:14b (think on, T=0.6), num_ctx 8192, top_k 12, pool 30, qwen3-embedding:0.6b, qwen2.5vl:7b (ingest only). Default arm = same with unified_engine_enabled=false and table_query_enabled=false. |
| Models / GPU | qwen3:14b, qwen3-embedding:0.6b, qwen2.5vl:7b present; `ollama ps` empty before start; nothing else on GPU during the run. |
| Import (scratch library, /tmp scratchpad) | 20/20 documents ingested, 0 failed, 1508 s (25 min); 133,583 chunks (population CSV 69,844 and GDP CSV 59,248 are one chunk per row). Both scans OCR'd (33 and 35 chunks, text produced). Structured evidence present for 19 of 20 documents (none for rfc9293_tcp.txt). Tables extracted: BEA 24, FDIC 28, Transformer 4, CSF 4, Berkshire 2 each, DOE 2, 5 + 4 workbook tables, 1 per CSV; zero in CRADA/UBMTA/scans. The PDF table builder logged "N of N pdf cells matched neither a row nor a column band ... dropped" for several FDIC/BEA tables (e.g. 2x10 grids with 810-968 cells dropped). |
| Run | 120 rows (60 x 2), 0 harness errors, 0 timeouts, 0 resumes, no infrastructure incidents. Arm order randomised per question (seed 7, `order.json`). Warm-up: harness asks "What is this library about?" once per arm (8.6 s / 2.8 s), discarded, not one of the 60. |
| Concurrency | No other GPU work during the run. |

Subsets. "Full 60" = all questions. "Untouched 57" = 60 minus c01, d02 and s02, the three questions already run and seen in the E7a smoke run (doc 31 section 5). Secondary: "excluding the 5 flagged" = 55. Flagged items s02, s04, m04, u06, u09 are graded PROVISIONAL everywhere.

## 1. Default vs unified accuracy (frozen rubric, AI-graded)

Answerable = 50 (47 in the 57-subset); unanswerable = 10.

| | Default FULLY | Unified FULLY | Default / Unified PARTIAL | IC (confident error) | FALSE_REFUSAL | CORRECT_UNSUPPORTED | Abstention correct | Hallucinated |
|---|---|---|---|---|---|---|---|---|
| Full 60 | 21/50 (42.0%, CI 29.4-55.8) | 22/50 (44.0%, CI 31.2-57.7) | 3 / 5 | 3 / 1 | 21 / 20 | 2 / 2 | 9/10 / 9/10 | 1 / 1 |
| Untouched 57 | 20/47 (42.6%, CI 29.5-56.7) | 20/47 (42.6%, CI 29.5-56.7) | 3 / 5 | 2 / 1 | 20 / 19 | 2 / 2 | 9/10 / 9/10 | 1 / 1 |
| Excl. 5 flagged (55) | 21/47 (44.7%) | 22/47 (46.8%) | 1 / 3 | 3 / 1 | 20 / 19 | 2 / 2 | 7/8 / 7/8 | 1 / 1 |

Secondary "adjusted" scoring (never replaces the frozen one): t04 and t06 were CORRECT_UNSUPPORTED under the mechanical overlap rule, but I verified the cited chunks do contain every required fact (t06 chunks hold N = 6, 512 and h = 8; t04 chunk states the six Functions), i.e. a mechanical-rule false negative. Adjusted FULLY: full 60 default 23/50 (46.0%), unified 24/50 (48.0%); untouched 57: 22/47 (46.8%) both.

Headline: both arms answer fewer than half the answerable questions fully correctly; most loss is refusals (21 vs 20 false refusals of 50) concentrated in financial, CSV/XLSX and PDF-table categories. The two arms are statistically indistinguishable.

## 2. Paired analysis (FULLY_CORRECT, answerable)

| Set | both | only unified | only default | neither | McNemar exact p |
|---|---|---|---|---|---|
| Full 60 (n=50) | 20 | 2 | 1 | 27 | 1.00 |
| Untouched 57 (n=47) | 19 | 1 | 1 | 26 | 1.00 |

Only four questions differ in label between arms:
- f07 (BEA GDP): default FALSE_REFUSAL (table-guard reply) -> unified FULLY_CORRECT (improvement; note its prose is muddled but contains 3.4% and 4.9%).
- d02 (earthquake row count): default INCORRECT_CONFIDENT ("12 entries", true 28) -> unified FULLY_CORRECT via table route (improvement; d02 is a smoke question, excluded from the 57).
- d01 (largest-magnitude quake): default INCORRECT_CONFIDENT (stated 6.5) -> unified PARTIAL (magnitude and timestamp correct, event name missing).
- t08 (base Transformer training): default FULLY_CORRECT -> unified PARTIAL (table route returned 100K steps only, omitted 12 hours). This is a REGRESSION.
Both are small: one net question; no significant difference. Questions share documents (clustered: 15 of 50 answerable depend on the 5 Berkshire/FDIC/BEA PDFs, 8 on two CSVs), so effective N is below 50 and CIs above understate uncertainty.

## 3. Accuracy by category (FULLY / answerable; abstention correct / unanswerable) - frozen, default | unified

| Category | Default FULLY | Unified FULLY | Partial d/u | Conf. error d/u | False refusal d/u | Abstention d/u |
|---|---|---|---|---|---|---|
| Contracts | 12/12 | 12/12 | 0/0 | 0/0 | 0/0 | 2/3 (u01 hallucinated) | 2/3 |
| Financial | 1/8 | 2/8 | 0/0 | 0/0 | 7/6 | 2/2 |
| Technical | 6/8 (+2 CU) | 5/8 (+2 CU) | 0/1 | 0/0 | 0/0 | 2/2 |
| CSV/XLSX | 0/8 | 1/8 | 0/1 | 3/1 | 5/5 | 1/1 |
| PDF tables | 0/6 | 0/6 | 0/0 | 0/0 | 6/6 | 1/1 |
| Scanned | 2/4 | 2/4 | 1/1 | 0/0 | 1/1 | 1/1 |
| Multi-document | 0/4 | 0/4 | 2/2 | 0/0 | 2/2 | n/a |

(Technical CU = t04, t06, both arms.) Contracts is the only strong category; financial, CSV/XLSX, PDF-table and multi-document are close to failure in both arms. Scanned items s02/s04 are PROVISIONAL.

## 4. Abstention and confident errors

| | Default | Unified |
|---|---|---|
| Correct abstention (of 10) | 9 | 9 |
| Hallucinated on unanswerable | 1 (u01) | 1 (u01) |
| Confident factual errors, answerable (of 50) | 3 (d01 "6.5", d02 "12", d03 "607") | 1 (d03 "607") |
| Total confident errors (of 60) | 4 (6.7%) | 2 (3.3%) |
| False refusals (of 50) | 21 (42%) | 20 (40%) |
| Material unsupported claims | 0 observed | 0 observed |

u01 ("Which state's law governs the NCCoE CRADA template?"; reference: no governing-law clause): both arms answered "laws of the United States" quoting NIST CRADA Article 11.2, i.e. attributed a different document's clause to the NCCoE template (document-resolution error). u01 is not one of the 5 flagged. d03's "607" (true 639.503 km) is a number lifted from a retrieved row; unified did not route it to the table path ("no document, clause or table signal"). Caution: the 9/10 correct abstentions coexist with a 40% refusal rate on answerable questions, so abstention here is not evidence of discrimination.

Grading policy note: 16 answers beginning "I could not give a reliable answer from this table ..." (followed by an irrelevant row dump) or "Docket did not calculate this ... table cannot be read reliably" were counted FALSE_REFUSAL (override of the pre-grader's PARTIAL, which only detects refusal phrases). Five answers (s04, m01 x2 arms, m04 x2) that gave one correct fact and declined the rest were counted PARTIAL, overriding the pre-grader's FALSE_REFUSAL. d02 default ("12 entries") was INCORRECT_CONFIDENT, overriding the pre-grader's FULLY_CORRECT (regex matched "28" inside the listed record numbers). These are the most debatable calls (section 10).

## 5. Citation reliability

| | Default | Unified |
|---|---|---|
| Citation support among non-refused answerable answers (frozen mechanical rule) | supported 23, partial 3, unsupported 3 | supported 23, partial 3, unsupported 4 |
| Citations total / outside the question's named document(s) | 75 / 7 | 85 / 9 |

Outside-document citations occur in c01 (NCCoE chunk added to NIST question; same text), c08 (unified), the Berkshire questions (other year's letter in the refusal dump), m03 unified, and u01 (NIST chunk used for NCCoE). Where answers were correct, the cited chunk usually contained the supporting text; known mechanical false negatives: t04, t06. Some "supported" labels rely on derived-aggregate leniency (d02, d03, p06) and do not show that the cited rows justify the number (d02 default and d03 both arms were wrong yet "supported"). Table-route answers cite column-header/value cells rather than row evidence.

Authorization: the benchmark has no per-question scope and a single scratch library of the 20 corpus documents; the only checks possible were (a) every citation resolves to a chunk and a document in that library (all did), and (b) citations from documents other than the question's named documents (counts above; none involved a document that should be unreachable). No authorization violation is assessable and none was observed.

Required-evidence retrieval recall (observable only through the harness wrapper on hybrid search plus cited chunks; mean fraction of supporting passages found): default 0.677 over 50 answerable (31 full, 13 zero); unified 0.708 over 40 measured. UNMEASURED for unified (identity or executed table route, not through the wrapper): c02, c03, c12, t07, t08, d01, d02, d06, d07, d08. Not success, not failure. Note recall is high (1.0) on f01-f06/p02/p03/p06 yet answers refused: retrieval is not the main cause there.

## 6. Latency (seconds, wall clock of `ask`, warm model, single run)

| Set | P50 | P95 | max | mean |
|---|---|---|---|---|
| Default, 60 | 10.3 | 36.2 | 62.5 | 14.8 |
| Unified, 60 | 10.9 | 38.8 | 57.5 | 15.4 |
| Default, 57 | 9.9 | 36.2 | 62.5 | 14.9 |
| Unified, 57 | 10.3 | 39.5 | 57.5 | 15.6 |

By category (P50 / P95 / max), default | unified: contracts 10.0/20.6/32.3 | 9.6/15.7/17.1; financial 25.9/44.5/51.2 | 30.8/41.1/43.3; technical 9.6/15.6/17.2 | 10.4/16.9/17.6; CSV/XLSX 9.1/16.1/17.2 | 3.9/12.6/15.8; PDF tables 8.4/23.2/29.1 | 9.4/37.8/45.0; scanned 11.5/53.0/62.5 | 15.9/34.7/38.5; multi-doc 23.3/35.2/36.2 | 34.6/54.1/57.5.
By type: answerable default 11.3/36.2/62.5, unified 13.6/41.2/57.5; unanswerable default 6.0/8.7/9.9, unified 7.7/9.2/9.3. Correct (FULLY) answers P50 11.1 vs 12.9.
By executed route (unified, n=60): text 50 (11 of them were routed to "table" and fell back to text, including f08, t02, t06, p02, p03, p06, m01, u02, u04, u07, u09): P50 12.7, P95 41.2, max 57.5 (default on same questions 10.5/36.2/62.5); table 6: P50 3.4, max 4.5 (default same questions 9.5, max 17.2); identity 4: P50 11.9, max 13.7 (default 12.1). Table-route executions (no generation) are ~3x faster than the default text path, but they are only 6 of 60 and 2 of those 6 are the questions where it caused a regression or only a partial answer (d01, t08) while d02 is a gain (d06 table route refused with a headings limitation).
Generation dominates (mean 14.4-14.7 s of ~15 s); search is ~0.05 s; compute (table planning) averaged 0.87 s in unified. The unified router adds no measurable overhead beyond noise (P50 +0.6 s; arm order was randomised but cache/thermal effects are not controlled).

## 7. Ranked failure causes (primary cause per non-fully-correct answer; AI classification)

Counts are rows (default + unified); default 30 non-correct rows, unified 29 (unanswerable hallucinations included; correct abstentions excluded).

| Rank | Cause | Default | Unified | Evidence |
|---|---|---|---|---|
| 1 | Retrieval | 15 | 6 | passage not in the 12 retrieved chunks: p01, p04, p05 (FDIC), d04, d05 (CSV rows among 69k/59k single-row chunks), d07, d08 default, f02, m02, m03 default, m04, d01-d03 default, m01 default; recall 0 |
| 2 | Generation / answer-path gate | 7 | 6 | passage retrieved (recall 1.0) but the answer is "could not give a reliable answer from this table" or "I don't know": f01, f03-f06 both arms, f07 default, d06 default; includes prose questions (Berkshire) hijacked by a table-reliability reply; m03 unified; m01 unified (evidence retrieved, model used a "###" heading chunk) |
| 3 | Extraction | 5 | 8 | FDIC table cells dropped at structure build (p02, p03, p06 retrieved but unreadable), xlsx headerless columns ("table cannot be read reliably": d06, d07, d08 unified), OCR/scan (s02, s04: retrieved Brown chunk holds only the case title; suspected, NOT investigated) |
| 4 | Routing | 0 | 3 | unified sent d03, d04, d05 down the text route ("no document, clause or table signal") although they name CSV data; 11 table-routed questions fell back to text (not failures by themselves) |
| 5 | Citation / benchmark-mechanical | 2 | 2 | t04, t06 cited chunks do support the answer; frozen overlap rule says unsupported/partial |
| 6 | Operation planning | 0 | 2 | d01 (max op without the event name), t08 (lookup of "train steps" only) |
| 7 | Document resolution | 1 | 1 | u01 NCCoE vs NIST CRADA |
| - | Benchmark uncertainty | - | - | s02, s04, m04, u06, u09 reference flags; m04 reference itself ambiguous (30.8 vs 30.9) |

Caveat: causes are inferred from recorded retrieval and answers, not from controlled ablation; categories 1-3 overlap (for instance the FDIC cells dropped at extraction also hurt retrieval).

## 8. Confidence intervals and limitations

Wilson 95% CIs are given in section 1. The arms' intervals overlap almost completely (e.g. 29.4-55.8 vs 31.2-57.7). N is 50 answerable and 10 unanswerable; discordant pairs are 3; McNemar p = 1.0; a difference smaller than roughly 10 questions is not detectable. Questions cluster by document and by failure mode (the Berkshire group of six fails together), so the independence assumption behind the CIs is optimistic. Single run with T = 0.6: run-to-run variance unmeasured (identical questions with identical retrievals gave different answer wording across arms). AI-authored references, AI grading, regex fact patterns, a derived-aggregate leniency, and several overrides of the pre-grader (listed above); the 5 flagged items are provisional; scans are derived image-only copies of two clean US Reports files; a "current data" corpus (Census, datahub) cannot be byte-reproduced; the pre-grader's refusal regexes mis-detect some answers; the blind sheet stripped arm labels but unified answers contain tell-tale phrases ("Computed by Docket"), so blinding was partial; the grader (an AI) also read the rubric and the references before grading.

## 9. Highest-impact remaining improvements (supported by this run; not implemented)

1. Table and numeric-fact answer path. 13 of 59 non-correct rows (and almost all financial, PDF-table and XLSX failures) are refusals even where the passage was retrieved (recall 1.0): the "could not give a reliable answer from this table" gate fires on prose questions (Berkshire, BEA) and on unreadable tables. Fix the gate's trigger and fallback to ordinary text answering, and fix PDF/xlsx table extraction (dropped cells, headerless columns). Potential: up to about 18 of the 50 answerable questions.
2. Retrieval for single-row CSV data and FDIC-style tables. 22 failing rows had recall 0; the CSV questions (d04, d05) and FDIC (p01, p04, p05) never reached the passage among tens of thousands of row chunks. The unified router should send "according to the ... CSV" questions to the table path (it did not for d03-d05).
3. Table operation planning: return the entity/context columns with aggregate answers (d01), and handle multi-attribute questions (t08), so the table route does not regress answers the text route got right; plus check scan OCR/chunking for the Brown date (s02, s04) only after this evaluation (not examined here).
Not supported by this data: more models, claim verification, coverage guard (disabled).

## 10. Human-review queue

| Item | Why |
|---|---|
| s02, s04, m04, u06, u09 | flagged references; all PROVISIONAL. u06/u09 were graded CORRECT_ABSTENTION in both arms; s02 FALSE_REFUSAL both; s04 PARTIAL both; m04 PARTIAL both (reference 30.8 vs 30.9) |
| u01 | not flagged, but "no governing-law clause in NCCoE CRADA" rests on string search; check the NCCoE text before counting the arms' answers a hallucination |
| Pre-grade overrides | the 16 table-guard replies counted FALSE_REFUSAL (f01-f07, m03 unified, p02, p03 rows); the 5 PARTIAL calls (s04, m01, m04, plus G-level splits); d02 default (IC) |
| d01 unified, f07 unified | PARTIAL for missing event name vs arguably fully correct; muddled phrasing but correct values |
| t04, t06 | mechanical citation rule vs actual cited chunks (adjusted scoring shown) |
| c01, c08 | cited a second document; c06-c08 depend on the template wording being accepted |
| Regressions (unified worse than default) | t08 only (FULLY -> PARTIAL); also d01 is better in confidence but still not fully correct |
| Reference reliability | derived aggregates d02, d03, p06; Census workbook and datahub CSV hash-only frozen |

## 11. GO / NO-GO for broader internal testing

Criteria (stated in advance of this recommendation; thresholds are mine, not the project's):
1. Confident-error rate on answerable and hallucination on unanswerable at or below 5% combined: unified 2/60 = 3.3% (met; default 6.7% not met). Hallucination 1/10 (u01) is a concern but a single document-confusion case.
2. No systematic regression of unified vs default: one regression (t08) and two gains; not significant (met).
3. Latency P95 under about 45 s on a 14B local model: unified P95 38.8 s, max 57.5 s (met for a local tool; slow for interactive use).
4. Fully-correct rate on answerable at least about 70% overall and no category below 40% among categories users will rely on: unified 44% overall; financial 25%, CSV/XLSX 12.5%, PDF-table 0%, multi-doc 0% (NOT met).
5. False-refusal rate at most 20%: unified 40% (NOT met).

Recommendation: CONDITIONAL GO for broader internal testing of contracts, technical documents and scanned legal text only (contracts 12/12 FULLY in both arms; technical 8/8 correct), with users told that financial tables, PDF tables, spreadsheets/CSV and multi-document comparison frequently return "I don't know" or a table-unreliable message; NO-GO for any claim of general readiness or for relying on those categories. The unified engine is safe to include (no measured harm, lower confident-error count, big speed-up on the few table-routed queries) but shows no demonstrated accuracy gain over default in this run. The headline weakness is shared by both arms, so it is not caused by the unified engine. The wording of this recommendation depends on unvalidated AI grades; the human-review queue should be cleared first.
