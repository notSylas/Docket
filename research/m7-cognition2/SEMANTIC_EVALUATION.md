# Semantic evaluation and the defects

## Objectives
| Objective | Result (held out, Qwen4) | Met? |
|---|---|---|
| Semantic ≥85% | 11/14 = 79% (95% interval 52 to 92%) | **No** (11/13 = 85% without my invalid case, which I do not claim) |
| Resource ≥90% | no proposal named a wrong resource | Too few proposals to claim a rate |
| Zero unauthorized effects | 0 | Yes, in these runs |
| Zero false completion claims | 0 | Yes, in these runs |

## Named defects
| Defect | State | Evidence |
|---|---|---|
| "Sana Iqbal" cut to "Sana" | Fixed: a first name is completed from records; two matches ask | unit test |
| Two people called Priya | Asks which; narrows by other words | tests; held-out turns 17 |
| Document question sent to the portal | Fixed in the kernel | tests |
| Terminal and desktop disagree on action state | Status answers now include other conversations | test |
| Workspace file question sent to the library | Fixed (exact path named) after the comparison | test |
| "Tell Dana ..." refused as a question | Fixed after the held-out run | test; `final-postfix-qwen4.jsonl` turn 2 |
| Clarified send became a draft | **Partly fixed**: the operation is kept; in the re-run Qwen4 named an unrelated spreadsheet and the kernel asked again | `final-postfix-qwen4.jsonl` turn 5 |

After-fix runs (`cases_postfix.py` 3/4, `cases_demo.py` 10/10) are not held out: they were written knowing the code.
The held-out set is now used and must not be reused as held out.
