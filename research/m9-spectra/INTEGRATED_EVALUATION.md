# Integrated evaluation

The author of the system also wrote the cases and expected results. Small samples; no claim of general reliability.

## Frozen (new data and wording, run once after freezing; `FROZEN.txt`, `frozen-*.json`)
| mode | script score | by hand |
|---|---|---|
| picture (multimodal) | 8/11 | 9/11 |
| OCR text | 1/3 | 1/3 |

Failures:
1. "Which shift packed the fewest crates?" was routed to the document library (both modes).
2. "What changed on that screen?" after a press answered "Nothing has changed since I last looked": the press had already updated the last look. Not fixed (found on frozen data).
3. OCR mode said a filled field (Badge type) was empty.
Hand correction: the picture-mode fields answer was right; the script rejected it for mentioning the optional field.

The OCR sample is small because the frozen allowance ran out. Structured page data answered the "where" case in this set without any model.

## Recorded audio (`audio.json`): 9/9 including both cancellations
Synthetic speech through the voice runtime; no microphone or speaker.

## Development (exposed): perception 8 questions, workflows 9 generations; see the other files.

## Regressions
The 85% semantic objective was **not re-measured** in M9 (no allowance allocated to it). Regression coverage is the deterministic suites below.

## Suites
| suite | result |
|---|---|
| Rust app workspace | 450 passed |
| voice runtime | 44 passed |
| gateway | 188 passed |
| browser adapter | 14 passed |
| provider | 2 passed |
| Python: unit top level | 3,136 passed, 4 skipped |
| Python: unit/eval, e2e | 304 and 30 passed |
| Python: unit/ingestion, unit/tui (per file) | 1234 passed |
| Python: integration | 22 skipped (need live services) |
| Python: `tests/gpu` | not run |

Total Python: 4704 passed. Running the test directories in one pytest process fails at collection (28 errors: two `conftest` modules share a name); run separately they pass. Workspace, actions, supervisor and visual tests are part of the Rust kernel suite.
