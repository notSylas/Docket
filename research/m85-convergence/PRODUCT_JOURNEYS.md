# M8.5: product journeys

Real daemon, fixtures and Qwen4 (`journeys.py`, `journeys.json`). The desktop window was not driven: approvals used the same API the desktop calls.

| Journey | Result |
|---|---|
| A. General conversation, interrupt | Question answered. "Shorter, please." failed (asked what to shorten, or looked for a checked result). Interrupting was tested only in simulation |
| B. Document question with a calculation | Total 1,700 correct, cited |
| C. Background report, unrelated question, status, return | Passed |
| D. Ambiguous recipient, clarify, preview, approval, mailbox | Passed; one message to the chosen person |
| E. Workspace report, approval, file | Passed; both budgets, nothing written before approval |
| F. Several tasks, cancel one by number | Passed; only that task cancelled |

After the journey run, two fixes were made (a question of its own during a clarification is answered; recall is only for listed results). The first is covered by a test.
