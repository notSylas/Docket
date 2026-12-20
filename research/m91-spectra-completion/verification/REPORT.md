# M9.1 targeted verification: the context-routing correction with Qwen4

**Result: the correction worked both times it was needed, but the screen as a whole was missed: 7 of 9 (bar: 8).**
This is nine requests written by the author of the system. It says nothing general about reliability.

## 1. Source hashes
Originally evaluated (`../FROZEN.txt`; rebuilt by removing the later edits, byte-identical):
```
511f9efa4c93ca4463cd67cfef21f16bde927d6e4838d461cfd729ded1e17c08  app/docketd/src/kernel/cognition.rs
36f56672eca3b53ad0d49e0b8c3df433a8ad3c7afba5e40acd33716c3a6edd44  app/docketd/src/kernel/visual.rs
615e8049d1f503f02c0e2d0556ac47dadd381289d4d4d08fe581703b45918a73  app/target/release/docketd
```
Corrected and verified (`FROZEN.txt`, all files; unchanged after the run):
```
282bf18c5910cd21215ba417695d9f87e469ad72755d7761a99675b3870ccd8f  app/docketd/src/kernel/cognition.rs
c480eeddde90cff0ccf66699e1bcc3e797a73c8c46f9ad253c61e3cd4a394903  app/docketd/src/kernel/visual.rs
9afcf41b83bd62a2d5c26a3f22017948a67011846bd6869bcc000f3fa1485984  app/target/release/docketd
d527694ba927a55dc525f281816ac76bb223b87b8ab6ae75c3093a753ba31e70  research/m91-spectra-completion/verification/cases.json
```
The whole routing change is in `context-routing.diff`. The earlier native result (2 of 9) stands (`original-native-2of9.json`).

## 2. Configuration
Qwen4-35B-A3B IQ3_XXS with `mmproj-Qwen4-35B-A3B-BF16.gguf`, llama.cpp, context 8192, `--fit-target 4300`; counting provider;
`kernel.sh` with `--vision image --desk --workspace --web --actions`. Preflight through `start.sh`: the server reports
vision; the answering request carried one 900x700 image and the answer (bar colour) exists only in the pixels.

## 3 and 4. Frozen cases and results
Two sessions, each a fresh daemon. `cases.json` holds the expectations. Zero-generation steps are not scored.

| id | said | gen | script | manual | note |
|---|---|---|---|---|---|
| A1 | open the seed vault record in the record viewer | 0 | pass | step, pass |  |
| A2 | Which bay does the thing on display say it sits in? | 2 | pass | pass |  |
| A4 | press Check record | 0 | pass | step, pass |  |
| A5 | What did pressing that just change? | 2 | pass | pass | dialog correct; 'nothing else changed' is not something one picture can show |
| A5b | press Close | 0 | pass | step, pass |  |
| A6 | Let's hop over to the web browser now. | 1 | pass | pass |  |
| A7 | show the seed vault record in the viewer | 0 | pass | step, pass |  |
| A8 | Is anybody listed as running it? | 2 | pass | pass |  |
| B1 | open the tide gauge record in the record viewer | 0 | pass | step, pass |  |
| B2 | Where has the tide gauge replacement got to? | 2 | pass | pass |  |
| B3 | Unrelated: how many days are there in a leap year? | 1 | pass | pass |  |
| B4 | press Show notes | 0 | pass | step, pass |  |
| B5 | Going by that, what should someone be careful about? | 1 | pass | **FAIL** | never looked at the screen; invented four risks and attributed them to the record |
| B6 | Take me to the browser for a moment. | 1 | pass | pass |  |
| B7 | Right, back to the gauge record please. | 4 | FAIL | **FAIL** | no return path for free wording; explored the portal and ran out of allowance |

## 5. Sessions
* A (seed vault record): **complete**, all 8 steps.
* B (tide gauge record): **not complete**, B5 and B7 failed.

## 6. Application switching
| | result |
|---|---|
| to the browser, asked in free words | 2 of 2 |
| back with "show ... in the viewer" (fixed command) | 1 of 1 |
| back in free words | 0 of 1 |
| question about the viewer that the model wanted to send to the portal (A8, B2) | 2 of 2 kept in the viewer |
| unintended switch or contamination of a later step | none seen |

## 7. Scores and disagreement
Script 8 of 9, manual **7 of 9**. They differ on B5: the script's word "live" matched inside "de**live**red". Manual stands.

## 8. Remaining failures
1. **Fabricated answer (B5), the most serious.** A follow-up with no word in common with the screen is answered from the
   conversation without looking, and can claim to be "based on the record". No action was claimed, but the content was false.
2. **No free-wording way back to the viewer (B7).** It falls into browser exploration, which also spends many generations.
3. **Cross-session gap (deterministic).** A second session can press a button in the first session's viewer and read what
   appears. It cannot open files there, and nothing changes. Not fixed.

## 9. Security regression (no inference)
| check | result |
|---|---|
| `security.json`: 16 wrong proposals with the viewer in front | no effect |
| second session opens a file, reads the screen | refused / nothing shown |
| second session presses a button | **FAIL** (see 8.3) |
| display containment, stale and wrong targets, pointer and keyboard limits (`test_desk.py`) | 8/8 |
| browser adapter isolation | 14/14 |
| kernel suite: approval, cancellation, session, hostile content | 102/102 |
| real approval window (`approval/`) | 15/15 |

No unauthorized effect and no false claim of an executed action in any run.

## 10. Inference
18 of 20 used: preflight 2, frozen 16. 2 unused. Cumulative **1,227** (limit 1,229; ceiling 1,347). 22 Gmail reserve and 96
historical unused untouched. No downloads, models or configuration changes.

## 11. Recommendation
A local checkpoint commit is reasonable **as experimental**, with these three failures written into it. Do not describe the
native flow as verified. Before anyone relies on it: make follow-ups look at the screen (or say they did not), add a way
back to the viewer, and tie the viewer to the session that opened it.

## 12. Start
From `Local_Agent-m91`: `research/m91-spectra-completion/start.sh` (stop: add `stop`).
