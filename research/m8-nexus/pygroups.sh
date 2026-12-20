#!/bin/bash
# Unit files in four shared processes (as a plain `pytest` run shares them), with a stack dump if one test stalls.
#   research/m8-nexus/pygroups.sh OUTDIR
repo="$(cd "$(dirname "$0")/../.." && pwd)"; out="$1"; mkdir -p "$out"; cd "$repo/backend"
files=(tests/unit/test_*.py); n=${#files[@]}; q=$(( (n + 3) / 4 ))
for i in 0 1 2 3; do
  timeout 420 .venv/bin/python -m pytest "${files[@]:$((i*q)):$q}" -q -p no:cacheprovider -o faulthandler_timeout=90 > "$out/g$i.log" 2>&1; echo "g$i rc=$? $(tail -1 "$out/g$i.log")" > "$out/g$i.sum" &
done; wait; cat "$out"/g*.sum
