#!/usr/bin/env bash
# The test build of the window (scripted pages, pictures, dialog answers), kept apart from the one the launcher uses.
set -euo pipefail
ui="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../app/kivon-ui" && pwd)"
(cd "$ui" && npm run -s build >/dev/null)
TAURI_CONFIG='{"app":{"security":{"capabilities":["main",{"identifier":"shots","windows":["main"],"permissions":["allow-shot"]}]}}}' \
  CARGO_TARGET_DIR="$ui/src-tauri/target/shots" cargo build --manifest-path "$ui/src-tauri/Cargo.toml" --release --offline --features shots
