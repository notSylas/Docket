# M7 / Cognition II: results, 2026-12-20

Labels: **local** = measured here; **test** = deterministic tests with a scripted model; **real** = a real local model;
**vendor** = published by others; **unverified** = not checked. No person used microphone, speaker or screen.

## Summary
- Qwen4-35B-A3B runs well on the RX 9070 XT through llama.cpp, fully on the card. It made the best decisions of the three
  models compared, on a small set I wrote myself.
- Magnitude runs it and streams experts, but was slower here and nearly exhausted system memory.
- The workspace and test-application capability works end to end, with approval, on synthetic files.
- The semantic target of 85% on held-out requests was **missed: 79%** (11/14).
- Recommendation: Qwen4 on llama.cpp as an opt-in experimental setting; Ollama with Qwen3.5 stays the default. Buy no
  hardware.

## Start it
```bash
# Recommended experimental configuration (Qwen4)
research/m7-cognition2/qwen4.sh up --data ~/docket-m7-scratch --sample --mail --web --actions --workspace
# Default model (Qwen3.5 on Ollama), same features
app/kernel.sh up --data ~/docket-m7-scratch --sample --mail --web --actions --workspace
```
Add voice from the app. Use a new or existing scratch folder only. After `up` exits, both stop; after `start`, use `stop`.

## The 25 questions
1. **Does Magnitude run here?** Yes (real, local), release 0.3.41, sandboxed.
2. **Backend?** Vulkan 1.3. Not ROCm (vendor docs; local hardware view agrees).
3. **Does it stream experts across GPU, RAM, SSD?** Yes. Its log places a partial bank; source reads with io_uring and
   O_DIRECT (source-derived).
4. **Does it run Qwen4?** Yes, from the local files: 4 answered requests.
5. **Quantization and artifacts?** IQ3_XXS with Q8 n-gram table and BF16 projector, pinned and hash-checked
   (`QWEN4_FEASIBILITY.md`).
6. **Requirements?** 15.8 GB GPU memory alone, 13.9 to 16.56 GB shared; 38.2 GB of disk.
7. **Cold and warm performance?** llama.cpp: load 4.2 s cold, 1.7 s warm; decision about 1.0 s; 64 to 71 tokens/s.
   Magnitude: first request 201 s, then 1.6 to 5.7 s; 46 to 50 tokens/s.
8. **Does it improve semantics?** Probably: 20/20 against 16/20 (Qwen3.5) and 18/20 (GPT-OSS) on identical inputs; 11/14
   against 8/14 end to end. Not statistically proven (p = 0.125).
9. **Context and resources?** 2K, 4K, 8K work with almost the same memory. 16K and above not tested.
10. **Against Qwen3.5 and GPT-OSS?** `MODEL_COMPARISON.md`.
11. **Coexists with KIVON?** Yes with the shared setup: 16.56 of 17.1 GB peak, 0.5 GB spare.
12. **Adaptive use justified?** No.
13. **Cognition defects fixed?** All named ones but one fully; "clarified send stays a send" is partly fixed
    (`SEMANTIC_EVALUATION.md`).
14. **Workspace capabilities?** List, search, stat, read, compare, question a file; create, rename, copy, edit with exact
    preview, approval, precondition check and read-back. No delete, recursion, shell or overwrite without preview.
15. **Native applications?** Two sandboxed headless test programs: list, open one approved file, status, close. No real
    desktop application or window.
16. **Workflows end to end?** A (search, question, save summary), B (documents, mail, portal page, local note), C (open in
    viewer, question, close), D (portal change), revocation: run through the launched app with scripted readings; A, C, D
    and injection also with real Qwen4 (10/10, `final-demo-qwen4.jsonl`). B only scripted.
17. **Security verified?** By test: default deny, escapes (traversal, absolute, symlink, magic link, hard link, special
    files), approval, preconditions, revocation, hostile file text. Not verified: hostile same-user processes, a short
    race on rename and copy, mount crossing, the no-openat2 path. No external review.
18. **Multimodal?** Feasible: 3/3 on clean synthetic images. Not integrated.
19. **Unverified?** Physical voice use; long sessions; variance (single runs); reasoning xhigh; Magnitude tuning; GPT-OSS
    end to end; image input with speech loaded; source revision equals Magnitude binary.
20. **Inference and download totals?** 154 of 180 generations; about 39 of 60 GB (`RESOURCE_LEDGER.md`).
21. **Source files changed?** `INVENTORY.md`.
22. **Reconstructible?** `checkpoint/` holds the sources over `d030b20` with hashes; a clean copy of that commit plus the
    checkpoint passed `cargo check` for the daemon and desktop (not a full test run). Weights, builds and scratch libraries
    are not in it; their pins are above. The M6.5 checkpoint is unchanged.
23. **Remaining failures?** Below.
24. **Recommended configuration?** llama.cpp + Qwen4 IQ3_XXS, `-c 8192 --fit-target 4300`, reasoning off, no MTP,
    experimental only.
25. **Startup command?** Above.

## Failure examples
- Spoken "data import" was transcribed "data in port", and the search ran on "port" (real, `voice-qwen4.json`).
- "The Harbour Foods one." after a send: Qwen4 once named `Harbor-Sales-2026.xlsx`; the kernel asked again
  (`final-postfix-qwen4.jsonl`).
- Qwen3.5 sent `SUM(data/project-budgets.csv)` to the calculator, which refused it (`final-qwen35.jsonl`, turn 5).
- A document question in scripted mode surfaced a raw error, "'response'", when the worker got a malformed reply. The
  malformed reply was my proxy's fault; the unfriendly message is the product's and remains.
- One group of Python test files stalled when run together; each passes alone. Not diagnosed.

## Tests at the end
Rust: daemon 217, desktop 167, protocol 33, voice runtime 44, all passing; Clippy without errors (2 warnings).
Python: browser adapter 12 passing; gateway suites passing (2 skipped); backend parts passing except
`test_two_documents_are_calculated_separately_and_combined_on_one_scale` (failed before this work too) and one test that
fails only under load. The backend and gateway runs predate the last few daemon and voice edits, which do not touch them.

## Reproduce
`eval/FROZEN.sha256`; `python3 gate.py 11599 LEDGER CAPTURE`, then `eval/compare.py` and `eval/final.py`;
`llama.sh start 8192 [--fit-target 4300]`; `speed.py`; `multimodal/probe.py`; `voice_e2e.py`. The scripts assume this
machine's paths and the session's scratch folder. Test approval mode (`KERNEL_APPROVAL_TEST=1`) lets any local process
approve: fixtures only.

## Next, if wanted
A fresh held-out set written by someone else, run several times; speech-recognition robustness; fix the last
clarification case; move the Ollama-to-llama.cpp adapter out of the measurement proxy.
