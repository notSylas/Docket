#!/bin/bash
# One pytest process per file, 4 at a time, 300 s each.   research/m8-nexus/pytests.sh OUTDIR [files relative to backend/]
repo="$(cd "$(dirname "$0")/../.." && pwd)"; out="$1"; shift; mkdir -p "$out"; cd "$repo/backend"
[ $# = 0 ] && set -- tests/unit/test_*.py tests/e2e/test_*.py
printf '%s\n' "$@" | xargs -P4 -I{} bash -c 'n=$(basename {} .py); s=$(date +%s); timeout 300 .venv/bin/python -m pytest {} -q -p no:cacheprovider > "'"$out"'/$n.log" 2>&1; echo "$n rc=$? $(($(date +%s)-s))s $(tail -1 "'"$out"'/$n.log")"' | tee "$out/summary.txt"
