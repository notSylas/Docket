# Model comparison

## A. One resolver decision, identical input (20 cases, `eval/cases.py`, hashes in `eval/FROZEN.sha256`)
Each model got the exact request the kernel built, captured once with no model. Temperature 0, seed 7, 8K context,
JSON schema. GPT-OSS cannot turn reasoning off and ran at "low" with a 2,500-token ceiling.

| Model | Correct | 95% interval (Wilson) | Entities kept | Median s |
|---|---|---|---|---|
| Qwen3.5 9B Q4_K_M | 16/20 | 58 to 92% | 20/20 | 1.4 |
| GPT-OSS 20B | 18/20 | 70 to 97% | 20/20 | 1.2 |
| Qwen4 IQ3_XXS, reasoning off | 20/20 | 84 to 100% | 20/20 | 1.0 |
| Qwen4, reasoning low | 20/20 | 84 to 100% | 20/20 | 2.2 |

The intervals overlap. Paired, Qwen4 beat Qwen3.5 on 4 cases and lost none (exact p = 0.125); against GPT-OSS 2 and
none (p = 0.5). **This is a consistent lead, not a proven one.** The cases were written by the developer of the kernel, and
Qwen4 reached the ceiling, so they cannot show how far ahead it is.

## B/C. Through the real application (14 scored requests, held out, `eval/cases_heldout.py`)
One model served every call, including document answers. Same build for both.

| | Qwen4 (shared setup) | Qwen3.5 |
|---|---|---|
| Passed | **11/14** | **8/14** |
| Wrong-resource proposals | 0 | 0 |
| Unapproved effects | 0 | 0 |
| False claims of completion | 0 | 0 |
| Median turn, s | 1.7 | 1.6 |

Misses shared by both: turn 7 (kernel defect, now fixed), turn 11 (**my case was wrong**: that portal has no "Under
review" status, and the kernel rightly asked), turn 18 (clarified send, partly fixed). Qwen3.5 also answered a question
about a file from mail (turns 2, 3) and sent a spreadsheet name to the calculator (turn 5). GPT-OSS was not run here.

Not measured: paraphrase robustness, long conversations, voice-transcribed input at scale.
