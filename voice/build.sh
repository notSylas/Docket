#!/usr/bin/env bash
# Builds the voice program where the window looks for it (voice/runtime/target/release). Used by `./docket start`.
cd "$(dirname "${BASH_SOURCE[0]}")/runtime" || exit 1
# The unpacked development files, where this checkout has them; otherwise the system's own.
if [ -d ../build/sysroot ]; then . ./env.sh; fi
exec cargo build --release --offline -q --target-dir target
