#!/usr/bin/env bash
# Builds the optional Obscura binary from the pinned commit (packaging/obscura/OBSCURA.lock). Not run by the product build;
# it needs network once for the Rust crates and the prebuilt V8 archive unless those are cached.
#   OUT=<dir> [OBSCURA_SRC=/path/to/checkout | OBSCURA_REPO=<git url>] CARGO_TARGET_DIR=<scratch> packaging/obscura/build-obscura.sh
# With neither OBSCURA_SRC nor OBSCURA_REPO the repository recorded in OBSCURA.lock is used. Offline: CARGO_NET_OFFLINE=true
# and RUSTY_V8_ARCHIVE=/path/to/librusty_v8.a. The patch named in the lock is applied to the checkout.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMMIT="$(sed -n 's/^commit=//p' "$HERE/OBSCURA.lock")"
OUT="${OUT:?set OUT to an output folder}"; mkdir -p "$OUT"
if [ -z "${OBSCURA_SRC:-}" ]; then
  OBSCURA_REPO="${OBSCURA_REPO:-$(sed -n 's/^repository=//p' "$HERE/OBSCURA.lock")}"
  OBSCURA_SRC="$(mktemp -d "${TMPDIR:-/tmp}/obscura-src.XXXXXX")"
  git -C "$OBSCURA_SRC" init -q && git -C "$OBSCURA_SRC" fetch -q --depth 1 "$OBSCURA_REPO" "$COMMIT" && git -C "$OBSCURA_SRC" checkout -q FETCH_HEAD
fi
[ "$(git -C "$OBSCURA_SRC" rev-parse HEAD)" = "$COMMIT" ] || { echo "error: $OBSCURA_SRC is not at the pinned commit $COMMIT" >&2; exit 1; }
PATCH="$HERE/$(sed -n 's/^patch=//p' "$HERE/OBSCURA.lock")"
echo "$(sed -n 's/^patch_sha256=//p' "$HERE/OBSCURA.lock")  $PATCH" | sha256sum -c --quiet
# Apply once; an already patched checkout is accepted. Any other local change is refused.
if ! git -C "$OBSCURA_SRC" apply --reverse --check "$PATCH" 2>/dev/null; then
  git -C "$OBSCURA_SRC" diff --quiet HEAD || { echo "error: $OBSCURA_SRC has local changes that are not the recorded patch" >&2; exit 1; }
  git -C "$OBSCURA_SRC" apply "$PATCH"
fi
[ "$(git -C "$OBSCURA_SRC" diff HEAD | git patch-id --stable | cut -d' ' -f1)" = "$(git patch-id --stable < "$PATCH" | cut -d' ' -f1)" ] || { echo "error: the checkout differs from the pinned commit by more than the recorded patch" >&2; exit 1; }
( cd "$OBSCURA_SRC" && cargo build --release -p obscura-cli --bins --features render --locked )
BIN="${CARGO_TARGET_DIR:-$OBSCURA_SRC/target}/release/obscura"
"$HERE/package-obscura.sh" --binary "$BIN" --out "$OUT"
