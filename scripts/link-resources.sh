#!/usr/bin/env bash
# Shows, and with --apply creates, the links from this checkout to the environments and models that are not in Git.
#   tooling/link-resources.sh                 report what each link points at (changes nothing)
#   tooling/link-resources.sh --apply         create only the links that are missing
# DOCKET_RESOURCE_ROOT is the folder that holds backend/.venv, voice-rd/models and the other historical locations. It has NO default:
# nothing in this checkout assumes where an older checkout lives. An existing file, folder or link is never replaced or moved.
# (Development convenience only; the installed product never uses these links.)
set -euo pipefail
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
[ -n "${DOCKET_RESOURCE_ROOT:-}" ] || { echo "link-resources: set DOCKET_RESOURCE_ROOT to the folder that holds the older environments and models (there is no default)." >&2; exit 2; }
root="$DOCKET_RESOURCE_ROOT"
apply=0; [ "${1:-}" = "--apply" ] && apply=1
links=(
  "services/document-worker/.venv:backend/.venv"
  "services/document-worker/.venv-worker:research/external-tech-eval/.venv"
  "services/voice/.venv:voice-rd/.venv"
  "services/voice/.venv-kivon:voice-rd/.venv-kivon"
  "services/voice/.venv-pocket:voice-rd/.venv-pocket"
  "services/voice/.venv-supertonic:voice-rd/.venv-supertonic"
  "services/voice/.venv-kitten:voice-rd/.venv-kitten"
  "services/voice/models:voice-rd/models"
  "services/voice/build:voice-rd/build"
)
bad=0
for pair in "${links[@]}"; do
  link="$repo/${pair%%:*}"; target="$root/${pair#*:}"
  if [ -L "$link" ]; then
    if [ -e "$link" ]; then echo "ok       ${pair%%:*} -> $(readlink "$link")"; else echo "BROKEN   ${pair%%:*} -> $(readlink "$link")"; bad=1; fi
  elif [ -e "$link" ]; then echo "present  ${pair%%:*} (a real folder; left alone)"
  elif [ ! -e "$target" ]; then echo "absent   ${pair%%:*} (nothing at $target)"; bad=1
  elif [ "$apply" = 1 ]; then ln -s "$target" "$link"; echo "created  ${pair%%:*} -> $target"
  else echo "missing  ${pair%%:*} (would link to $target)"; bad=1
  fi
done
exit "$bad"
