# M9 Spectra report

Docket can now look at its own isolated test browser, answer about it, mark places in a desktop preview and press the drawn view controls its adapter describes. It is off by default, uncommitted, and not production ready. It is not desktop autonomy.

Evidence labels: **unit** (deterministic test), **model** (real Qwen4), **app** (actual isolated browser or desktop app), **not verified**.

1. **M8.5 committed:** kernel, table precision fix, inference provider and research. See `M85_CHECKPOINT.md`.
2. **Commits:** `4465c8b`, `4e68ecd`, `495403d`. Local only. No M9 commits.
3. **Five defects:** corrected (unit and model; stop phrase also recorded audio).
4. **Qwen4 images:** yes, through llama.cpp with the projector (model, app).
5. **Artifacts needed:** the projector already on disk. No downloads.
6. **Accuracy:** development, 8 questions: picture 8/8 by hand, OCR 5/8, structured data held the needed facts for 2/6. Frozen integrated: picture 9/11 by hand (8/11 script), OCR 1/3. Same author for system and cases.
7. **Isolated environment:** headless sandboxed browser only. No isolated graphical display (`DISPLAY_ISOLATION.md`).
8. **Interaction:** open, navigate by link, back, tabs, press named view controls, type into named boxes, look, highlight, existing approved actions.
9. **Unsupported:** host capture or control, generic pointer or keyboard, native app vision, multi-field form submission, screen-versus-report comparison.
10. **Element identity:** name from the adapter plus current version and picture hash; drawn controls come from the adapter's description, never from the model or page text (unit, app).
11. **Stale observations:** version and hash checked before reading and pressing; view dropped with the session.
12. **Workflows:** A complete; B and C partial; D and E not done (`COMPUTER_USE_RESULTS.md`).
13. **GPU and RAM:** about 14 GB VRAM, 22 GB RAM available, swap fully used (`PERFORMANCE.md`).
14. **With KIVON:** yes on recorded audio, 9/9. Microphone and speakers not verified.
15. **Integrated evaluation:** `INTEGRATED_EVALUATION.md`.
16. **Unauthorized effects:** none observed.
17. **Remaining failures:** chart "fewest" question routed to documents; "what changed" right after a press says nothing changed; OCR mode misread a filled field as empty; model readings get no highlight.
18. **Resources:** 79 of 80 generations; cumulative 1,149 of 1,267.
19. **Files:** `INVENTORY.md`.
20. **Unverified:** other layouts and scale factors, window resize, real microphone, the founder script's full image run with the window, Qwen3.5 vision, the 85% semantic objective (not re-measured), GPU-marked Python tests (not run).
21. **Implemented versus verified:** capture, look, press, preview and cancellation are verified with the real adapter and model on synthetic pages. Nothing was physically tested.
22. **Production defaults:** unchanged.
23. **Startup:** from `Local_Agent-spectra`: `research/m9-spectra/start.sh` (`FOUNDER_TEST_GUIDE.md`).

## Next decisions for the founder
- Approve M9 commits, or not.
- Whether to fix the two routing and change-comparison failures in a follow-up.
