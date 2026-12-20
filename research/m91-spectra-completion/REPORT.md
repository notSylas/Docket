# M9.1 Spectra completion

Experimental, off by default, uncommitted, **not production ready**. Docket can now view and press a small set of controls in
**one application written for this test**, on its own virtual display. That is not general computer use.

The frozen evaluation was weak for the native flow (2 of 9). The cause was found and fixed afterwards, but the fix has
**not** been re-run on the real model.

Labels: **det** deterministic test, **model** real Qwen4, **gui** real window or isolated application driven automatically,
**none** not verified. No physical human testing was done.

1. **M9 checkpoint:** `e0de005`, `9c7ba9b`, `1a953fd` (`M9_CHECKPOINT.md`).
2. **Display requirements:** an X server. Xvfb from Ubuntu's package, unpacked in the repository, no administrator rights
   (`DISPLAY_FEASIBILITY.md`).
3. **Isolation:** bubblewrap with its own network, processes and user; no home, no host display, clipboard or keyboard (det,
   with host canaries). Shared kernel; not a virtual machine (`DISPLAY_ISOLATION.md`).
4. **Native interaction:** open a workspace file, read, ask about it, press view buttons, type short text, scroll, close.
   Refuses changes (det, gui, model in development).
5. **Multi-field form:** fill from a file, correct one field, one preview, approval, submission, check (det, model, gui).
6. **Desktop approval:** real release app on a private display, real clicks, 15/15 (gui, scripted model, not a human).
7. **Screen versus file:** background comparison with quotations and sources; only the same project (det; model once).
8. **M9 defects:**
   * Chart question routed to documents: fixed (det, model).
   * "What changed?" said nothing changed: fixed, plus two further gaps found here (det; model for one of them).
   * Filled field read as empty: field values now come from the application, not the picture (det, model).
9. **Swap:** full before Docket starts and unchanged during runs: historical. What first filled it was not observed
   (`MEMORY_PROFILE.md`).
10. **Memory:** about 16 GB VRAM and 20 GB available RAM.
11. **Visual task time:** 3 to 6 s per look; press or type 0.4 s (`INTEGRATED_EVALUATION.md`).
12. **Independent evaluation:** frozen, same author: **12 of 20** exercised (native 2/9, portal 8/9, clinic 2/2), 3 not
    exercised. No unauthorized effect.
13. **Tests:** 458 Rust app, 44 voice, 188 gateway, 14 browser, 2 provider, 8 display, 4,704 Python passed (one flaky
    assertion passed on rerun). GPU tests not run.
14. **Resources:** 60 of 60 generations; cumulative 1,209 of 1,327. One approved download.
15. **Unsupported or unverified:** arbitrary applications; changes through a native application; drag, menus, shortcuts,
    file dialogs; accessibility discovery; a new unfamiliar layout; visual comparison of a native application to a file;
    voice for three of ten cases; microphone and speakers; a human using the approval window; the real model on any change
    made after the frozen run.
16. **Start** (from `Local_Agent-m91`):

        research/m91-spectra-completion/start.sh

    Stop with the same command followed by `stop`. In the app try: `open the pump record in the record viewer`,
    `press Check record`, `what changed?`. The window itself was checked with `app/kernel.sh`'s approval path, not with this
    script's window.

Also noted: M9's `start.sh` does not load the image projector (`--mmproj`), so its image mode would not have worked; this
script passes it.

## Suggested next step
Re-run the native flow on the real model with a small new allowance, on new wording, before any commit that claims it works.
