#!/usr/bin/env bash
# The isolated display: a private X server (Xvfb), one registered test application and its controller, together in one
# sandbox with no network, no home and no way to the host display. Only the session directory is writable.
#   desk.sh SESSION-DIR [--size WxH] [--scale 1|2] [--probe]
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
session="$(realpath "$1")"; shift
[ -x "$here/vendor/usr/bin/Xvfb" ] || { echo '{"fatal":"Xvfb is not installed under computer-control/visual/vendor"}'; exit 1; }
exec bwrap --die-with-parent --new-session --unshare-all --clearenv \
  --setenv PATH /usr/bin:/bin --setenv HOME /tmp/home --setenv LANG C.UTF-8 --setenv PYTHONDONTWRITEBYTECODE 1 --setenv NO_AT_BRIDGE 1 \
  --ro-bind /usr /usr --symlink usr/lib /lib --symlink usr/lib64 /lib64 --symlink usr/bin /bin \
  --ro-bind /etc/fonts /etc/fonts --proc /proc --dev /dev --tmpfs /tmp --dir /tmp/home \
  --ro-bind "$here/vendor/usr/bin/Xvfb" /opt/desk/Xvfb --ro-bind "$here/desk.py" /opt/desk/desk.py --ro-bind "$here/records.py" /opt/desk/records.py \
  --bind "$session" /session --chdir /tmp --remount-ro / \
  -- /usr/bin/python3 -I /opt/desk/desk.py --session /session "$@"
