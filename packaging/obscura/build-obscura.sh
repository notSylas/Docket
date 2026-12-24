#!/usr/bin/env bash
# Builds the optional Obscura binary from the pinned commit (packaging/obscura/OBSCURA.lock). Not run by the product build;
# it needs network once for the Rust crates and the prebuilt V8 archive unless those are cached.
#   OBSCURA_SRC=/path/to/checkout  [or OBSCURA_REPO=<git url>]  CARGO_TARGET_DIR=<scratch>  OUT=<dir>  packaging/obscura/build-obscura.sh
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMMIT="$(sed -n 's/^commit=//p' "$HERE/OBSCURA.lock")"
OUT="${OUT:?set OUT to an output folder}"; mkdir -p "$OUT"
if [ -z "${OBSCURA_SRC:-}" ]; then
  [ -n "${OBSCURA_REPO:-}" ] || { echo "error: set OBSCURA_SRC (a checkout) or OBSCURA_REPO (a git url); the upstream url is not recorded in this repository." >&2; exit 2; }
  OBSCURA_SRC="$(mktemp -d "${TMPDIR:-/tmp}/obscura-src.XXXXXX")"
  git -C "$OBSCURA_SRC" init -q && git -C "$OBSCURA_SRC" fetch -q --depth 1 "$OBSCURA_REPO" "$COMMIT" && git -C "$OBSCURA_SRC" checkout -q FETCH_HEAD
fi
[ "$(git -C "$OBSCURA_SRC" rev-parse HEAD)" = "$COMMIT" ] || { echo "error: $OBSCURA_SRC is not at the pinned commit $COMMIT" >&2; exit 1; }
( cd "$OBSCURA_SRC" && cargo build --release -p obscura-cli --bins --features render --locked )
BIN="${CARGO_TARGET_DIR:-$OBSCURA_SRC/target}/release/obscura"
"$HERE/package-obscura.sh" --binary "$BIN" --out "$OUT"
