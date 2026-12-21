#!/usr/bin/env bash
# Compatibility entry point: this moved to tooling/launch/alpha.sh.
exec "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../tooling/launch/alpha.sh" "$@"
