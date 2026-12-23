#!/usr/bin/env bash
# Installs a built package into a bubblewrap sandbox (read-only host, empty /home /tmp /run, own network namespace with only
# loopback, scrubbed environment, no access to this checkout or any existing venv) and checks, in order:
#   install (+ menu entry) -> moved to a path with a space -> doctor -> headless daemon: import, ask, SIGTERM leaves nothing ->
#   Renaissance window on its own Xvfb: screenshot, a typed question through the window, SIGTERM leaves nothing ->
#   shared-daemon session (survives, docket-stop ends it) -> pre-existing daemon is not stopped by the window launcher ->
#   egui fallback window: SIGTERM stops the daemon it started -> uninstall (data kept; data removal needs the confirm flag).
# The model server is a scripted stand-in (stub_ollama.py): no model, no generation. All audio and the human are absent.
#   packaging/verify/isolated-install-check.sh PACKAGE.tar [--xvfb /path/to/Xvfb] [--shots DIR]
# Without --xvfb (or a system Xvfb) the window phases are skipped and reported as SKIPPED.
set -euo pipefail
TAR=""; XVFB=""; SHOTS=""
while [ $# -gt 0 ]; do case "$1" in --xvfb) XVFB="$(realpath "$2")"; shift 2 ;; --shots) mkdir -p "$2"; SHOTS="$(realpath "$2")"; shift 2 ;; *) TAR="$(realpath "$1")"; shift ;; esac; done
[ -n "$TAR" ] || { echo "usage: $0 PACKAGE.tar [--xvfb PATH] [--shots DIR]" >&2; exit 2; }
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
command -v bwrap >/dev/null || { echo "bwrap not installed" >&2; exit 2; }
[ -n "$XVFB" ] || XVFB="$(command -v Xvfb || true)"
W="$(mktemp -d)"; trap 'rm -rf "$W"' EXIT
mkdir -p "$W/work/home" "$W/work/run" "$W/pkg" "$W/work/docs" "$W/xvfb" "$W/shots"; chmod 700 "$W/work/run"
ln "$TAR" "$W/pkg/pkg.tar" 2>/dev/null || cp "$TAR" "$W/pkg/pkg.tar"
cp "$HERE/stub_ollama.py" "$HERE/xdrive.py" "$W/work/"
printf 'Supply Agreement\n\nThe notice period for termination is 45 days.\n' > "$W/work/docs/agreement.txt"
BIND_X=(); [ -n "$XVFB" ] && [ -x "$XVFB" ] && { cp "$XVFB" "$W/xvfb/Xvfb"; BIND_X=(--ro-bind "$W/xvfb" /mnt/xvfb); }
cp "$HERE/inner.sh" "$W/work/inner.sh"
bwrap --ro-bind / / --dev /dev --proc /proc --tmpfs /home --tmpfs /tmp --tmpfs /run --tmpfs /root --tmpfs /mnt \
  --bind "$W/work" /mnt/work --ro-bind "$W/pkg" /mnt/pkg --bind "$W/shots" /mnt/shots "${BIND_X[@]}" --unshare-pid --unshare-ipc --unshare-net --die-with-parent \
  env -i PATH=/usr/bin:/bin HOME=/mnt/work/home XDG_RUNTIME_DIR=/mnt/work/run XDG_DATA_HOME=/mnt/work/xdg/d XDG_CONFIG_HOME=/mnt/work/xdg/c \
  XDG_CACHE_HOME=/mnt/work/xdg/k XDG_STATE_HOME=/mnt/work/xdg/s LANG=C.UTF-8 bash /mnt/work/inner.sh | tee "$W/result.txt"
if [ -n "$SHOTS" ]; then cp "$W"/shots/* "$SHOTS"/ 2>/dev/null || true; cp "$W/result.txt" "$SHOTS/isolated-check-output.txt"; fi
! grep -q '^FAIL' "$W/result.txt"
