#!/usr/bin/env bash
# Start or stop the pinned SearXNG container on 127.0.0.1:8888.   kivon/searxng.sh start|stop
set -euo pipefail
IMAGE=searxng/searxng@sha256:dd79ab04f65f3a68b5fcf5530b6fb51958b2e1e965c9e771318571e600fcd5f2   # 2026.12.16-8394d4f5b, AGPL-3.0
here="$(cd "$(dirname "$0")" && pwd)"
case "${1:-start}" in
  start)
    docker inspect kivon-searxng >/dev/null 2>&1 && { docker start kivon-searxng >/dev/null; exit 0; }
    # Only the settings file is mounted, read-only: the container takes ownership of any folder it is given.
    mkdir -p "$here/../data/kivon"; secret="$here/../data/kivon/searxng.secret"
    [ -f "$secret" ] || (umask 077; head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n' > "$secret")
    docker run -d --name kivon-searxng -p 127.0.0.1:8888:8080 -e SEARXNG_SECRET="$(cat "$secret")" \
      -v "$here/searxng/settings.yml:/etc/searxng/settings.yml:ro" "$IMAGE" >/dev/null ;;
  stop) docker rm -f kivon-searxng >/dev/null ;;
  *) echo "start|stop" >&2; exit 2 ;;
esac
