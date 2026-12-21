#!/usr/bin/env bash
# Compatibility entry point: this moved to services/inference/qwen4.sh.
exec "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/../../services/inference/qwen4.sh" "$@"
