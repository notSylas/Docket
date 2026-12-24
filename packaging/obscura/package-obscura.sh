#!/usr/bin/env bash
# Wraps an Obscura binary into the optional archive that `docket-obscura install` and `install.sh --with-obscura` accept.
# Checks the binary reports the pinned version, strips a copy, and writes a tar.gz with SHA256SUMS next to a checksum file.
#   packaging/obscura/package-obscura.sh --binary /path/to/obscura --out DIR
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN=""; OUT=""
while [ $# -gt 0 ]; do case "$1" in --binary) BIN="$2"; shift 2 ;; --out) OUT="$2"; shift 2 ;; *) echo "unknown option $1" >&2; exit 2 ;; esac; done
[ -x "$BIN" ] && [ -n "$OUT" ] || { echo "usage: $0 --binary FILE --out DIR" >&2; exit 2; }
WANT="$(sed -n 's/^version_string=//p' "$HERE/OBSCURA.lock")"
GOT="$("$BIN" --version 2>&1 | head -1)"
[ "$GOT" = "$WANT" ] || { echo "error: binary says '$GOT', the lock pins '$WANT'" >&2; exit 1; }
MARK="$(sed -n 's/^patch_marker=//p' "$HERE/OBSCURA.lock")"
grep -aqF "$MARK" "$BIN" || { echo "error: the binary lacks Docket's patch ('$MARK'); build it with build-obscura.sh" >&2; exit 1; }
NAME="docket-obscura-$(echo "$WANT" | sed 's/^obscura //; s/+/-/')-linux-x86_64"
mkdir -p "$OUT"; S="$(mktemp -d)"; trap 'rm -rf "$S"' EXIT
mkdir -p "$S/$NAME"
install -m 0755 "$BIN" "$S/$NAME/obscura"; strip "$S/$NAME/obscura" 2>/dev/null || true
cp "$HERE/OBSCURA.lock" "$S/$NAME/"
cp "$HERE/$(sed -n 's/^patch=//p' "$HERE/OBSCURA.lock")" "$S/$NAME/docket.patch"
printf 'Obscura (Apache-2.0), built from the commit pinned in OBSCURA.lock. Licence text: LICENSE.\nModified by Docket (docket.patch): the Markdown dump omits hidden text and lays out table spans. Read-only page reading only; see docs/OBSCURA.md in the Docket package.\n' > "$S/$NAME/NOTICE"
install -m 0644 "$HERE/LICENSE.obscura" "$S/$NAME/LICENSE"
( cd "$S/$NAME" && sha256sum obscura OBSCURA.lock NOTICE LICENSE docket.patch > SHA256SUMS )
tar -C "$S" -czf "$OUT/$NAME.tar.gz" "$NAME"
( cd "$OUT" && sha256sum "$NAME.tar.gz" > "$NAME.tar.gz.sha256" )
echo "$OUT/$NAME.tar.gz"; cat "$OUT/$NAME.tar.gz.sha256"
