#!/usr/bin/env bash
# Start the browser adapter inside its own namespaces: no network but a private loopback, no view of home, run or tmp.
# The adapter, the browser and the fixture site all live in here and go away together.
#   sandbox.sh SESSION_DIR [adapter options]        SESSION_DIR is the only writable host directory
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
session="$(realpath -m "${1:?session directory}")"; shift
mkdir -p "$session"; chmod 700 "$session"
args=(--unshare-user --unshare-net --unshare-pid --unshare-uts --unshare-cgroup-try --die-with-parent --new-session
      --tmpfs / --dev /dev --proc /proc --tmpfs /tmp --dir /run --dir /home)
# Empty root, then only executable/runtime assets. Confidential host roots do not
# depend on a mask list. Chrome's own sandbox and the worker's origin rules remain on.
for d in /usr/bin /usr/lib /usr/lib64 /usr/share/fonts /usr/share/fontconfig /usr/share/glib-2.0/schemas \
         /etc/fonts /etc/ld.so.cache /etc/alternatives/google-chrome /opt/google/chrome; do
  # A link stays a link: Chrome's launcher finds its files by following it.
  if [ -L "$d" ]; then args+=(--symlink "$(readlink "$d")" "$d")
  elif [ -e "$d" ]; then args+=(--ro-bind "$d" "$d"); fi
done
for d in /bin /sbin /lib /lib64; do
  if [ -L "$d" ]; then args+=(--symlink "$(readlink "$d")" "$d")
  elif [ -d "$d" ]; then args+=(--ro-bind "$d" "$d"); fi
done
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
  # Only an explicitly supplied disposable display, never the ambient desktop.
  display="${DOCKET_BROWSER_DISPLAY:-}"
  # Display numbers are compared, not spellings: `:12`, `:12.0` and `localhost:12` are one display.
  ambient="${DISPLAY:-}"; ambient="${ambient##*:}"; ambient="${ambient%%.*}"
  [[ "$display" =~ ^:([0-9]+)(\.[0-9]+)?$ ]] && (( 10#${BASH_REMATCH[1]} >= 10 )) \
    && ! { [[ "$ambient" =~ ^[0-9]+$ ]] && (( 10#$ambient == 10#${BASH_REMATCH[1]} )); } || {
    echo '{"fatal":"headed browser requires a distinct disposable DOCKET_BROWSER_DISPLAY (:N, N >= 10)"}'; exit 1;
  }
  n="${display#*:}"; n="${n%%.*}"
  args+=(--ro-bind "/tmp/.X11-unix/X$n" "/tmp/.X11-unix/X$n" --setenv DISPLAY "$display")
  # This optional file belongs to that disposable display; never infer an owner profile.
  auth="${DOCKET_BROWSER_XAUTHORITY:-}"
  [ -z "$auth" ] || args+=(--ro-bind "$auth" /tmp/.Xauthority --setenv XAUTHORITY /tmp/.Xauthority)
else
  args+=(--unshare-ipc)
fi
exec bwrap "${args[@]}" "$here/.venv/bin/python" -I "$here/worker.py" --session "$session" "$@"
