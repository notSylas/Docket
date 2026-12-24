# Q9 final rebuild (2026-12-24)

Zero model generations (stand-in model server; ledger stays 709). Nothing pushed; scratch prefixes only; real `~/.local/share/docket` and `~/.local/opt` untouched.

## Artifact (outside git; previous artifact 802495d60851 kept beside it)
`/home/pc/Desktop/Rajdeep_Dev/artifacts/docket-preview-2026-12-24/pkg/docket-linux-0.1.0+9c91b4f96aaa-linux-x86_64.tar`
- size 620,328,960 B (tar block padding makes it equal to the earlier tar; contents differ: docket-kivon hash changed, docketd unchanged)
- sha256 b00ada19dc1628d73ba0176fc4a75b828f785d7d8897aa7f4a291202cee22f94
- Optional Obscura archive unchanged: docket-obscura-0.1.0-dev-0f93485-linux-x86_64.tar.gz (45,633,151 B, sha256 e0b85a48bc8615eb199d1095fdad833732d37693d372f68a051c1c3c4599395f)
- Built from commit 9c91b4f96aaac3e3544bcf62197d02a5101bca4a (HEAD at build start; includes Q8 692db30, Q6 eb5251c, Q3/Q4 worker changes aba9d21). MANIFEST.json `commit` = that full hash.

## Build-script fix (packaging/build-dev-preview.sh, commit 9c91b4f)
The commit is read once at the start (`FULL_SHA`) and written to the manifest; the archive is taken from that hash, not from a later HEAD. The build fails if tracked
files in packaged paths are modified, now in archive mode too (previously only FROM_WORKTREE).
Build command: the one in Q9_PACKAGE_REPORT.md with OUT=.../pkg, PIP=Local_Agent/backend/.venv/bin/pip, WHEEL_SOURCE=.../inputs/wheelhouse-src,
LOCK=packaging/requirements-lock-cpu.txt, CARGO_TARGET_DIR=/home/pc/Desktop/Rajdeep_Dev/product-target-q9, WITH_MODELS=0, VOICE_SYSROOT=.../inputs/voice-sysroot, NAME_PREFIX=docket-linux. 139 pinned wheels verified.

## Verification
- `packaging/verify/lifecycle-check.sh PKG.tar --obscura OBSCURA.tar.gz`: **49 PASS, 0 FAIL** (artifacts/.../lifecycle-check-final.txt). This includes the orphan test
  (SIGTERM/SIGKILL of launcher, service, headless daemon, during an ask; no survivors, sockets removed).
- Window launch (vendored Xvfb, private display :97, never the host display; env -i, scratch HOME/XDG/DOCKET_DATA_DIR, prefix with a space, installed via install.sh):
  `docket-desktop` started the service (status ok, worker up, kernel capabilities listed, healthy within ~2 s) and opened the Renaissance window ("Docket", 1440x900,
  docket-kivon process) on the private display; a full-screen xwd capture was saved (artifacts/.../window-launch.xwd). Quit by closing the window (SIGTERM to the window
  process): the launcher exited by itself, rc 0, in 2 s; no process with the scratch path or data dir survived; Xvfb stopped afterwards.
  Start-up checks printed the expected WARNs (no Docling models, no speech models: not bundled).
- Not covered: human interaction with the window (automated only), click-through of the UI inside the installed package (Q8's smoke covers the debug build), voice with real audio.

## Requests for other owners
None.
