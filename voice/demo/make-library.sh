#!/usr/bin/env bash
# Build the scratch library from a copy of the fictional corpus in evals/suites/corpus-synthetic.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"; . "$here/scratch-env.sh"
corpus="$here/../data/corpus"
rm -rf "$corpus" "$DOCKET_DATA_DIR"; mkdir -p "$corpus" "$DOCKET_DATA_DIR"
cp -r "$here/../../../evals/suites/corpus-synthetic/." "$corpus/"
for d in "$corpus"/*/; do "$DOCKET_BIN" sources add "${d%/}" >/dev/null; done
"$DOCKET_BIN" ingest --all
"$DOCKET_BIN" status
