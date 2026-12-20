#!/bin/bash
# Snapshot every modified or untracked source over HEAD, with hashes, and verify it from a clean copy of HEAD.
#   research/m8-nexus/checkpoint.sh NAME [--check]     writes research/m8-nexus/NAME/; --check also runs cargo check there
set -eu
repo="$(cd "$(dirname "$0")/../.." && pwd)"; cd "$repo"
out="research/m8-nexus/$1"; mkdir -p "$out"
(git ls-files -m; git ls-files -o --exclude-standard) | sort -u |
  grep -Ev '^#/|^research/m8-nexus/[^/]*checkpoint|__pycache__|/target/|\.(gguf|bin|onnx|wav|flac|mp3|ogg|sqlite3?|db|sock|pyc|gz)(-wal|-shm)?$|(^|/)\.env' |
  while read -r f; do [ -f "$f" ] && [ ! -L "$f" ] && echo "$f"; done > "$out/files.txt"
git rev-parse HEAD > "$out/BASE_COMMIT"
tr '\n' '\0' < "$out/files.txt" | xargs -0 sha256sum > "$out/MANIFEST.sha256"
tar -czf "$out/sources.tar.gz" -T "$out/files.txt"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
git archive "$(cat "$out/BASE_COMMIT")" | tar -x -C "$tmp"
tar -xzf "$out/sources.tar.gz" -C "$tmp"
(cd "$tmp" && sha256sum --quiet -c "$repo/$out/MANIFEST.sha256")
echo "$(wc -l < "$out/files.txt") files verified from a clean extract, $(du -h "$out/sources.tar.gz" | cut -f1)"
if [ "${2:-}" = --check ]; then
  for p in docketd docket-app; do (cd "$tmp/app" && CARGO_TARGET_DIR="$repo/app/target/checkpoint" cargo check -q --all-targets -p $p 2>&1 | grep -E '^error' | head -5; exit "${PIPESTATUS[0]}"); echo "cargo check $p ok"; done
fi
