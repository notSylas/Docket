#!/usr/bin/env bash
# LEGACY, kept for reference: use ./docket. KIVON Private Release Candidate 02: one command. Desktop, daemon, worker and gateway on its own scratch library with the
# sample documents; start voice from the app ("Voice: off" -> "Start listening"). Experimental; not for consequential use.
#   scripts/launch/kivon-rc.sh [--mode private|connected]      start (Ctrl-C or closing the window stops it)
#   scripts/launch/kivon-rc.sh stop|status|diag|check          the same commands as scripts/launch/alpha.sh, on the release-candidate library
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export ALPHA_DATA="${KIVON_RC_DATA:-$HOME/docket-kivon-rc1}"
export KIVON_BANNER="KIVON private RC 02 - experimental"
# The new Supertonic voice is the default in this candidate so that it gets heard; Pocket George is one click away.
export KIVON_ENGINE="${KIVON_ENGINE:-supertonic}" KIVON_VOICE="${KIVON_VOICE:-F1}"
case "${1:-}" in
  stop|status|diag|gens|mic|voice|voices|prefs|type|check) exec "$here/alpha.sh" "$@" ;;
esac
"$here/alpha.sh" check || { echo "kivon-rc: fix the MISSING items first." >&2; exit 1; }
(cd "$here/../.." && cargo build --release --offline -q -p docketd -p docket-app) || { echo "kivon-rc: the desktop or daemon did not build." >&2; exit 1; }
(cd "$here/../../voice/runtime" && . ./env.sh && cargo build --release --offline -q) || { echo "kivon-rc: the voice runtime did not build." >&2; exit 1; }
exec "$here/alpha.sh" start --sample "$@"
