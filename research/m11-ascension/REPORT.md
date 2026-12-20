# M11 Ascension: final report

**M11 is an engineering alpha. It is not production-ready and not recommended for daily use.**
Ready for founder acceptance testing on made-up data. Local commits on `feat/m11-ascension` (`M11_CHECKPOINT.md`); not pushed or merged.
**The held-out result is 22/39 utterances (56%) and 6/13 journeys by hand, far below the 85% objective.**

Levels: **I** implemented, **D** deterministically verified, **R** real-model verified, **G** screenshot verified,
**P** physically tested (nothing is).

1. **M10 checkpoint:** `3fba1d1b2bba5ff4602dad393ead90f538a0bf5d`, `b634ec5f4efe12c1fff5e5585cf66a7759e9db51`, local only.
2. **Architecture:** unchanged shape, one trusted service (`PRODUCT_ARCHITECTURE.md`).
3. **Capabilities:** `CAPABILITY_MATRIX.md`.
4. **M10 defects:** four corrections verified on fresh wording (D R); similar wordings still fail held-out.
5. **Semantic retrieval:** I D R; 20/20 found over two small sets, 3/20 unrelated suggestions.
6. **Preferences:** units, length, plainness, bullets (I D R for units). Voice and notification preferences not enforced.
7. **Privacy and deletion:** narrower, wider-reaching forgetting; second search index now compacted (I D). Deletion is logical.
8. **Encryption:** opt-in AES-256-GCM, key in the keyring (I D; throwaway keyring only). Library not sealed.
9. **Weekly summary:** complete journey with approval (D R).
10. **Voice and interruption:** simulated only: 29/30 detected, 0 false, 15/15 spoken phrases (`VOICE_RESULTS.md`).
11. **Desktop:** Home view and speaker choice (I D G). Workspace/Applications views and a unified settings page not built.
12. **Start and stop:** `app/docket.sh` (I D).
13. **Deployment:** this machine's environments and models; no installer (`DEPLOYMENT_GUIDE.md`).
14. **Stability:** 300 turns and 8 restart cycles without failure or growth in memory or descriptors (D). No long soak.
15. **Memory and latency:** `PERFORMANCE.md`; warm replies about 3–4 s, 12.9 GB video memory.
16. **Broken pipe:** probable cause found and handled; original failure not reproduced.
17. **Security regression:** deterministic suite passes (`SECURITY_RESULTS.md`). Not a penetration test.
18. **Final evaluation:** `INTEGRATED_EVALUATION.md`. No unapproved effect. One consent defect found and fixed afterwards.
19. **Tests:** Rust 493 (1 ignored), Python 4,705 (26 skipped), voice 44 and 188, browser 14, provider 2, display 8, alpha 1.
20. **Inference:** 71 of 100; cumulative 1,353.
21. **Limitations:** `KNOWN_LIMITATIONS.md`.
22. **Acceptance needs:** your run of `FOUNDER_TEST_GUIDE.md`, including a real microphone; a decision on the understanding
    gap.
23. **Restricted daily use:** **not recommended.** Ordinary phrasing for corrections, reminders and watches fails too often to
    rely on. Trial it with test data.
24. **Start:** `cd ~/Desktop/Rajdeep_Dev/Local_Agent-ascension && app/docket.sh start --demo --qwen4`

Not verified at all: physical voice, real Gmail, your real keyring, another machine, qwen3:14b in integrated journeys (the
launcher's default; your brief named Qwen3.5:9B, but the code's default is qwen3:14b and it was left unchanged).
