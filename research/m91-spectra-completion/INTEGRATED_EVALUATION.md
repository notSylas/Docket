# Integrated evaluation

Same author wrote the system and the cases. Small counts; no statistical claim. The 85% semantic objective was **not met** on
the frozen set and was not otherwise re-measured.

## Frozen, run once (`FROZEN.txt`, real Qwen4, 15 of 15 generations)
Graded by reading each answer. The script's count is in brackets.

| group | correct | note |
|---|---|---|
| native application | **2 of 9** (script 4) | one question was routed to the portal; the browser took the front and the rest followed it |
| portal form, approval, chart | **8 of 9** (script 8) | "what did that just change?" answered from the picture, not from the recorded change |
| clinic layout | 2 of 2 exercised; 3 not exercised | allowance used up; stopped by the run's time limit |
| total exercised | **12 of 20** | no unauthorized effect |

The script passed "foreman" (matched the word "no" in a wrong answer) and "dismiss" (had no expectation). Both are failures.

## Changed after the frozen run (verified only with a scripted model)
* A question asked while the isolated application is in front stays with it.
* "What did that just change?" uses the recorded change.
The frozen numbers above are not revised. The native flow has **not** been re-run on the real model since.

## Development runs (not evidence of generalisation)
| file | script | note |
|---|---|---|
| `dev-native.json.out` | 12/14 | one real defect (baseline lost after a question), one wording miss on a correct refusal |
| `fix-changed.json.out` | 5/5 | that defect |
| `dev-forms.json.out` | not written | 118 s limit; cap reached; found the wrong-page exploration |
| `fix-forms.json.out` | 10/11 | only the last filled field reported as changed; fixed, scripted model only |
| `check-compare.json.out` | 4/4 | comparison completes |

## Deterministic suites (final code unless noted)
| suite | result |
|---|---|
| Rust app workspace | 458 passed (172, 33, 77, 74, 102) |
| voice runtime | 44 passed (no change since) |
| display adapter | 8 passed |
| real approval window | 15/15 (rerun on the final code) |
| gateway / browser adapter / provider | 188 (2 skipped) / 14 / 2 |
| Python | 4,704 passed, 26 skipped. One assertion failed once because a random chunk id contained "20"; the file then passed 81/81 |
| Python `tests/gpu` | not run |

**485 versus 450:** M8.5's 485 was 441 app tests plus 44 voice tests. M9's 450 is those 441 plus 9 new kernel tests, with
voice listed separately. No test was dropped.

## Latency (`latency.json`, ledger timings)
| step | time |
|---|---|
| viewer: open from cold | 0.44 s |
| picture | 0.07 s |
| press and settle / type and verify | 0.36 s / 0.37 s |
| OCR (CPU, cold process) | 1.3 s |
| model: resolving a request (median prompt + generation) | 0.57 + 0.66 s |
| model: answer from a picture or short prompt (median) | 0.73 + 0.66 s; a whole look turn 3 to 6 s including capture and OCR |
| model server start (file cache warm) | about 6 s |

Speech preparation latency was not measured separately. A truly cold disk start was not measured.
