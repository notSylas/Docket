# Docket: speed and accuracy report

Compiled 28 December 2026 from runs recorded on 26 December. No new runs were made for this report.

## 1. Summary

| Question | Answer |
|---|---|
| How long does a document question take? | **About 2.8 seconds** typically (median), 4.5 seconds for 9 in 10, 7.6 seconds at worst |
| How long to understand the question and prepare? | About **1.4 seconds**, almost all of it the model reading the question |
| How long to search the documents? | About **0.04 seconds** (tens of files), about 0.2 seconds with 5,000 files including table lookup |
| How long to write and check the answer? | About **0.8 seconds** for a two-step question; a third step adds about 1 second |
| How accurate? | **63 of 85 answerable questions (74%)**, with **no wrong answers** in that run |
| When it does answer, how often is it right? | **63 of 70 (90%)** |
| On documents it had not been tuned on, an earlier build | 47 of 79 (59%) |
| Weakest areas | Sums and averages (4 of 15), comparisons (4 of 10) |
| Ready for production? | **No.** Small synthetic tests, no independent check, one machine |

**Read these figures as a diagnosis, not a benchmark.** The test documents are made up, short and few. The same AI wrote
the questions and graded the answers. Each figure comes from one run.

## 2. Test setup

| Item | Value |
|---|---|
| Answer model | `qwen3.5:9b-q4_K_M` on Ollama, reasoning off |
| Search model | `qwen3-embedding:0.6b` |
| Machine | AMD Ryzen 9 9950X3D, Radeon RX 9070 XT (16 GB), 32 GB memory, Ubuntu |
| Path tested | The real service, one question at a time, model already loaded |
| Main accuracy run | 100 questions (85 answerable, 15 with no answer in the files), 23 documents |
| Build of main run | `4466fd1e`, with search-first routing on, which is now the default |

## 3. Where the time goes

```mermaid
flowchart TD
  A["Question arrives<br/>under 0.01 s"]:::card
  B["Model understands the question<br/>about 1.35 s (estimate)"]:::card
  C["Search files and prepare the passages<br/>about 0.04 s"]:::card
  D["Model writes, then code checks<br/>about 0.8 s"]:::card
  E["Sometimes a further model step<br/>about 1 s more"]:::card
  F["Answer shown"]:::card
  A --> B --> C --> D --> E --> F
  classDef card fill:#16A34A14,stroke:#16A34A,stroke-width:2px
```

The answer appears all at once, after its checks. Docket does not stream unchecked text.

### 3.1 Phase split, current setup

Method: each question's start time and duration were matched against the timestamp of every model call in the call
record. All 100 questions matched exactly. The split below covers document questions.

| Phase | Two-step questions (37) | Three-step questions (50) |
|---|---|---|
| Before the first model call | 0.00 s | 0.00 s |
| First call to second: understand, search, prepare | 1.39 s | 1.46 s |
| Second call to third: first draft and check | none | 1.02 s |
| Last call to finish: write and check | 0.82 s | 0.95 s |
| **Typical total (median)** | **2.27 s** | **3.53 s** |

Phase medians do not add up exactly to the total median. For 9 in 10 questions the first phase is under 1.66 s (two
steps) and 1.81 s (three steps).

- The "understand" figure of about 1.35 s is an **estimate**: the measured phase, less the search time measured
  separately without a model (section 3.5).
- The third step is in most cases a second answer draft, made when the first could not be checked against the sources.
  This comes from the recorded event list; the reason for each was not examined.

### 3.2 By number of model steps

| Model steps | Questions | Median | Mean | 9 in 10 within |
|---|---|---|---|---|
| 1 | 11 | 1.49 s | 1.63 s | 2.40 s |
| 2 | 37 | 2.27 s | 2.26 s | 2.75 s |
| 3 | 50 | 3.51 s | 3.74 s | 5.05 s |
| 4 or more | 2 | 3.6 to 6.6 s | | |

### 3.3 By type of question

| Type | Questions | Median | 9 in 10 within | Slowest |
|---|---|---|---|---|
| Single fact | 20 | 3.07 s | 3.48 s | 4.42 s |
| Reworded question | 16 | 3.07 s | 3.69 s | 5.18 s |
| Table lookup | 18 | 2.58 s | 3.85 s | 4.14 s |
| Sum, count, average | 15 | 2.40 s | 4.62 s | 7.63 s |
| Comparison across files | 10 | 4.73 s | 6.34 s | 6.63 s |
| Follow-up | 6 | 2.48 s | 3.20 s | 3.63 s |
| No answer in the files | 15 | 2.06 s | 3.80 s | 5.24 s |

### 3.4 Consistency across four recorded runs

| Run | Questions | Median | Mean | 9 in 10 | 95 in 100 | Slowest |
|---|---|---|---|---|---|---|
| Current setup | 100 | 2.78 s | 2.99 s | 4.46 s | 5.19 s | 7.63 s |
| Same questions, search-first off | 100 | 3.13 s | 3.02 s | 4.60 s | 5.35 s | 7.46 s |
| Held-back set | 93 | 2.99 s | 3.07 s | 4.74 s | 5.55 s | 7.05 s |
| First set, after fixes | 100 | 3.08 s | 3.19 s | 4.91 s | 5.84 s | 10.63 s |

### 3.5 Search time as the library grows

Measured without a model, after the fixes to spreadsheet rows and table loading.

| Files | Search and table routing, median | 95 in 100 | Library size on disk |
|---|---|---|---|
| 81 | 35 ms | 69 ms | 8.5 MB |
| 519 | 61 ms | 106 ms | 88 MB |
| 5,000 | 230 ms | 469 ms | 2.4 GB, about 0.39 GB after index compaction |

Before those fixes, the slowest 1 in 20 at 5,000 files took 24 seconds. Question timings with a model have not been
measured on a large library.

### 3.6 Importing documents (before the fixes above)

| Files | Time |
|---|---|
| 35 | 18 s |
| 81 | 25 s |
| 519 (438 added) | 104 s more |
| 5,000 (4,481 added) | 1,013 s more, about 19 minutes in total |

No file failed. Scanned pages were read by OCR, with errors. Document parsers used 8 to 12 GB of memory at peak.

### 3.7 Memory

| Item | Use |
|---|---|
| Service, idle | 23 MB |
| Service after use | about 200 MB |
| Answer model on the graphics card | 5.8 GB |
| Search model on the graphics card | 2.4 GB |
| Search process peak, 23 / 519 / 5,000 files | 0.2 / 0.3 to 0.8 / 2.2 GB |

## 4. Accuracy

### 4.1 Current setup

| Type | Correct | Share |
|---|---|---|
| Single fact | 20 of 20 | 100% |
| Reworded question | 15 of 16 | 94% |
| Table lookup | 16 of 18 | 89% |
| Follow-up | 4 of 6 | 67% |
| Comparison across files | 4 of 10 | 40% |
| Sum, count, average | 4 of 15 | **27%** |
| **All answerable** | **63 of 85** | **74%** |

| Outcome on answerable questions | Count |
|---|---|
| Correct | 63 |
| Refused | 15 |
| Passages shown without the result asked for | 7 |
| Wrong | 0 |

Of the 15 unanswerable questions, 13 were refused and 2 showed something related without claiming a false answer.
Across all 100: 76 correct. With 95% confidence, the true rate on answerable questions of this kind is at least 66%.
Zero wrong answers in 85 does not mean the rate is zero.

28 of the replies that were correct were quotations from the source rather than a reworded answer.

### 4.2 How it moved

| Run (26 December) | Answerable correct | Wrong, of all asked |
|---|---|---|
| First measurement | 48 of 85 (56%) | 3 of 100 |
| Same questions after fixes (tuned on them) | 62 of 85 (73%) | 3 of 100 |
| Held-back set, same fixed build | 47 of 79 (59%) | 5 of 93 |
| New set, search-first off | 59 of 85 (69%) | 1 of 100 |
| New set, search-first on (**current**) | 63 of 85 (74%) | 0 of 100 |

The sets differ, so only rows with the same questions compare directly. The last two rows use the same new set; the
4-question gain is too small to rule out chance (p = 0.125).

### 4.3 Changes made since the last full run

| Change | Measured effect | Not yet measured |
|---|---|---|
| Spreadsheet (CSV) rows indexed as whole rows | Correct passage found: 0 to 37 of 45 such questions | Effect on final answers |
| Table loading limited to the best matches | Slowest searches at 5,000 files: 24 s to 0.5 s | Effect on final answers |
| Unchecked calculations shown, labelled "not verified" | Replay of old drafts: 63 to 68 of 85 | No live run; rule was tuned on this data |

The last change **can show wrong results**: two altered test cases produced wrong figures under the label. It is on by
default.

### 4.4 Finding the right passage

| Files | All needed text found (255 questions) | Before the fix |
|---|---|---|
| 81 | 238 (93%) | 199 (78%) |
| 519 | 224 (88%) | 184 (72%) |
| 5,000 | 223 (87%) | 180 (71%) |

Finding the passage does not guarantee a correct answer.

## 5. Where we are lacking

### 5.1 Failure causes, held-back set (32 answerable misses)

| Cause | Misses | Since then |
|---|---|---|
| A correct draft was rejected or downgraded by the checks | 14 | Partly addressed for calculations |
| "How many" questions treated as calculations | 6 | Not rechecked |
| Table question could not be worked out, no fallback | 4 | Not rechecked |
| PDF table reader not available on the test machine | 2 | Setup issue |
| Answered from general knowledge without reading documents (both wrong) | 2 | Search-first added |
| Wrong computation, wrong passage read, search miss, lost follow-up subject | 4 | Not rechecked |

A separate test gave the model only the correct passages. It still answered only 56 of 85. So **search was not the main
limit on small libraries**; the checks and the table handling were.

### 5.2 Other gaps

- No test on real business documents, long documents, or many look-alike contracts with a live model.
- False "another document states otherwise" warnings between similar files.
- Voice never tried with a real microphone or speakers, so there is no spoken end-to-end timing.
- Web search, Gmail, a remote model server and the installed package are untested.
- One question at a time. No multi-user measurement.
- No independent qualification has passed.

## 6. How to improve, in order

| # | Action | Addresses | How we will know |
|---|---|---|---|
| 1 | Re-run the live accuracy set on today's code | Three changes not yet measured end to end | A new figure replaces 74% |
| 2 | Build a test set from real documents, graded by a person | Synthetic and self-graded results | Accuracy a stakeholder can rely on |
| 3 | Let the checks accept correct drafts (missing or neighbouring citation, heading context) | 14 of 32 held-back misses | Fewer refusals, wrong answers not higher |
| 4 | Do sums, counts and comparisons in code | 27% and 40% areas | Those two rows rise |
| 5 | Send table questions the table reader cannot handle to text search | Up to 10 of 32 misses | "How many" questions answered |
| 6 | Make the first model step cheaper (smaller model or fixed rules for plain questions) | About 1.35 s of every question | Median below 2 s, no accuracy loss |
| 7 | Show progress while working | Perceived wait | User feedback |

Proposed release targets, for your team to agree: at least 90% correct on answerable real-document questions, under 1%
wrong answers, and 9 in 10 answered within 5 seconds.

Actions 1 to 3 need permission for real model calls; the last full runs used about 250 calls per 100 questions.

## 7. Model choice

25 short synthetic cases per model, sent directly to the model server.

| | `qwen3:14b` | `qwen3.5:9b` (current) | `gpt-oss:20b` |
|---|---|---|---|
| Correct of 25 | 18 | 22 | 22 |
| Median reply time | 0.57 s | 0.78 s | 0.81 s |
| Time to first word | 0.06 s | 0.11 s | 0.53 s |
| Words produced per second (tokens) | 52 | 77 | 107 |
| Graphics memory in use | 12.0 GB | 8.1 to 8.4 GB | 14.5 GB |

With reasoning switched on, both Qwen models solved 7 of 8 hard cases but took 12 to 16 seconds.

## 8. Voice engine benchmarks

Component tests from the earlier voice research, on the processor, with computer-generated speech. They are **not** the
product's end-to-end voice timing, and the engines in use may differ.

| Component | Result |
|---|---|
| Speech to text, Whisper small.en | 0.66 s per clip of about 10 s; word error rate 0.105 |
| Speech to text, Whisper base.en | 0.20 s; word error rate 0.098 |
| Text to speech, Pocket (default) | first sound in 34 ms |
| Text to speech, Kokoro | first sound in about 0.6 s |

Not measured: Indian-English accuracy, noisy rooms, live microphone. Indian terms such as *lakh* and *paise* were
mis-heard.

## 9. What to say to stakeholders

**Safe to say**
- Runs fully on a local machine with a mid-range workstation graphics card.
- A typical document question takes about 3 seconds.
- In the latest internal test it answered about three in four questions correctly and gave no wrong answer.
- It prefers to refuse or quote the source rather than guess.

**Do not claim**
- "90% accurate": that is only the share among questions it chose to answer, on synthetic data.
- That it never gives wrong answers: earlier builds did, and the new "not verified" feature can.
- Production readiness, multi-user performance or voice quality.

## 10. Source records

Held outside this repository, in the workspace folder `Artifacts/reports`: `measure-2026-12-26`,
`measure-fresh-2026-12-26`, `measure-routing-2026-12-26`, `growth-2026-12-26` (and its `after` folder),
`unverified-calc-2026-12-26`, `unify-2026-12-26`, `model-compare-2026-12-26`. Voice figures are in `voice/REPORT.md`.
The call record used for the phase split is `research/ledgers/docket-generations.jsonl`.
