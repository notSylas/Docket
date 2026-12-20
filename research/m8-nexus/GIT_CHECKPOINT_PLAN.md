# Proposed local Git checkpoint (needs founder approval; nothing has been run)

Branch `feat/pdf-table-recovery`, HEAD `d030b20`. No push, merge, reset or stash change.

Never add: `#/` (holds a database, evidence store and vector index; inspect before anything else), model weights,
environments, recordings, build output, credentials, `research/*/*checkpoint*/` archives.

1. `git switch -c checkpoint/m1-m8-kernel` (keeps the current branch where it is).
2. Commit in four steps, each from an explicit path list, never `git add -A`:
   1. Kernel and applications: `app/` (no `target/`).
   2. Backend and tests: `backend/`, `evals/`.
   3. Voice: `voice-rd/` sources only (no models, environments or recordings).
   4. Research notes and documents: `research/`, `docs/`. You have asked that `.md` files not be committed without
      being asked, so leave this step out unless you want them.
3. Before each commit: `git diff --cached --stat`, and a scan of the staged diff for keys and addresses.
4. After: compare against `research/m8-nexus/m8-checkpoint/MANIFEST.sha256`.

M7 and M8 edit the same files, so the two cannot be committed separately; the M7 state is preserved in
`research/m8-nexus/m7-checkpoint/` instead.
