# Proposed local checkpoint commit (NOT executed; needs founder approval)

Run from repo root on branch feat/pdf-table-recovery. No push. Stash untouched. No AI co-author line (founder decision 2026-12-17).

    # 0. refresh the pins if any source file changes after this manifest
    git status --short                                  # confirm only expected paths
    # 1. stage exactly the inventory + candidate artifacts (explicit paths, never -A)
    git add -- $(cat research/candidate-2026-12-17-c/INVENTORY.txt)
    git add -- research/candidate-2026-12-17-c
    git add -- $(grep -v '/frozen-src/' research/candidate-2026-12-17-c/ARTIFACTS.txt)   # frozen-src optional: add separately if wanted (3.7 MB archival copy)
    # 2. verify nothing else is staged and no excluded path slipped in
    git diff --cached --name-only | grep -E '^(voice-rd|#/|docs/|evals/|archive/)|\.venv|/wheels/|/sources/|\.sqlite3|\.db$' && echo STOP || echo clean
    git diff --cached --stat | tail -1
    # 3. commit locally
    git commit -m "Experimental semantic-recovery candidate DOCKET-SEM-CAND-2026-12-17-C (flags off by default; not qualified)"
    # 4. record the commit id
    git rev-parse HEAD   # put into a follow-up note; do not edit MANIFEST.json in place

Explicitly excluded: voice-rd/, "#/" (stray local data dir), docs/research/upgrade/*.md (docs rule), evals/** (incl. the oracle_controls.py docstring edit and two untracked result jsonl), research/external-tech-eval/{.venv,wheels,sources}, __pycache__, the stash, the Rust binary under voice-rd/build.
Note: the manifest records the pre-commit HEAD (ebbd6f8) and file hashes; after committing, the candidate is identified by the new commit id plus those hashes.
