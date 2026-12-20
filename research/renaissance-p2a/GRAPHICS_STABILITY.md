# Graphics stability

**Symptom.** `corrupted double-linked list` (also `free(): corrupted unsorted chunks`) when the window exits.

**Origin.** SIGABRT in `WebKitWebProcess` during exit handlers: `malloc_consolidate` ← `_dl_deallocate_tls` ←
`pthread_join`, called from `/opt/amdgpu/lib/x86_64-linux-gnu/libgallium-26.0.0-devel.so`. AMD's add-on Mesa build is put
first by `/etc/ld.so.conf.d/20-amdgpu.conf`. The evidence points at that library's teardown; it does not identify the
faulty line.

| Library | Version |
|---|---|
| libwebkit2gtk-4.1 | 2.52.6-0ubuntu0.24.04.2 |
| AMD add-on Mesa | 26.0.0.70201 |
| Ubuntu Mesa | 25.2.8 |
| libgtk-3 | 3.24.41 |
| amdgpu-dkms / kernel | 6.16.13 / 6.8.0-146 |

**Reproduction** (Phase 1 probe window, full 35 s sessions):

| Setup | Aborts |
|---|---|
| AMD Mesa, approval-style (undumpable) | 7 of 36 |
| AMD Mesa, default | 1 of 12 |
| Ubuntu Mesa, undumpable | 0 of 36 |

Short sessions (exit after 1.5 s) never aborted: 0 of 75.

**Mitigation.** Where both builds exist, the window restarts itself once with Ubuntu's library directory first, before it
adopts the approval channel. It affects the window and its web processes only. No driver or system setting changed.
`KIVON_UI_GL=vendor` turns it off. The real window's web process was confirmed to load Mesa 25.2.8, and frame delivery was
the same on both (62 a second, worst gap 17 ms).

**Limits.** The abort rate was not remeasured on the real window. A later AMD or Ubuntu update could change either side.
The crash report from Phase 1 is still in `/var/crash`. egui is unaffected by this change.
