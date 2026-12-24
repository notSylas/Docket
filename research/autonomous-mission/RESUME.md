# How to resume
1. Read MISSION.md, PROGRESS.md, STATE.json, GENERATION_BUDGET.md here. 2. Inspect git status/log of /home/pc/Desktop/Rajdeep_Dev/Docket-product (branch recovery/intelligence-2026-12-24); canonical is /home/pc/Desktop/Rajdeep_Dev/Docket. 3. Verify the ledger: `wc -l research/ledgers/docket-generations.jsonl` (437 at start) against GENERATION_BUDGET.md. 4. Check running processes (pgrep -af "ollama|docketd|worker") and background agents; do not assume interrupted agents finished: inspect their commits/files. 5. Continue at STATE.json.next_action. Do not restart finished work; never run two GPU jobs.
6. The task queue is TASK_QUEUE.json (load it first); pick the highest-priority eligible task whose dependencies are done.

7. 2026-12-24 audit remediation assignment queued as S1, S2, AR1-AR4 (user order). It supersedes running the full regression and package build before the audit fixes.
