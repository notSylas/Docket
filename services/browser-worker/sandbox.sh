#!/usr/bin/env bash
# Start the browser adapter inside its own namespaces: no network but a private loopback, no view of home, run or tmp.
# The adapter, the browser and the fixture site all live in here and go away together.
#   sandbox.sh SESSION_DIR [adapter options]        SESSION_DIR is the only writable host directory
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
session="$(realpath -m "${1:?session directory}")"; shift
mkdir -p "$session"; chmod 700 "$session"
args=(--unshare-user --unshare-net --unshare-pid --unshare-uts --unshare-cgroup-try --die-with-parent --new-session
      --ro-bind / / --dev /dev --proc /proc)
for d in /home /root /run /tmp /var/tmp /media /mnt /srv; do [ -d "$d" ] && args+=(--tmpfs "$d"); done
args+=(--ro-bind "$here" "$here" --bind "$session" "$session" --chdir "$session"
       --clearenv --setenv PATH /usr/bin:/bin --setenv HOME /tmp --setenv LANG C.UTF-8 --setenv PYTHONDONTWRITEBYTECODE 1)
# The one other writable directory: the editable portal's records, when the kernel passes it.
headed=0; prev=""
for a in "$@"; do
  [ "$a" = --headed ] && headed=1
  if [ "$prev" = --state ]; then mkdir -p "$a"; chmod 700 "$a"; args+=(--bind "$a" "$a"); fi
  prev="$a"
done
if [ "$headed" = 1 ]; then
  # A visible window needs the display socket. That is a wider opening than headless: an X11 client can see other windows.
  [ -n "${DISPLAY:-}" ] || { echo '{"fatal":"no display for a headed browser"}'; exit 1; }
  n="${DISPLAY#*:}"; n="${n%%.*}"
  args+=(--ro-bind "/tmp/.X11-unix/X$n" "/tmp/.X11-unix/X$n" --setenv DISPLAY "$DISPLAY")
  auth="${XAUTHORITY:-$HOME/.Xauthority}"
  [ -f "$auth" ] && args+=(--ro-bind "$auth" /tmp/.Xauthority --setenv XAUTHORITY /tmp/.Xauthority)
else
  args+=(--unshare-ipc)
fi
exec bwrap "${args[@]}" "$here/.venv/bin/python" -I "$here/worker.py" --session "$session" "$@"
