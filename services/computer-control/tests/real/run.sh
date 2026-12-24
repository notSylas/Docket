#!/usr/bin/env bash
# Owner acceptance run for the linux-atspi backend. Everything is private: its own Xvfb, its own dbus session, its own
# AT-SPI bus, one disposable GTK test app. It never touches DISPLAY=:0 or the desktop session bus.
# Usage: tests/real/run.sh   (needs: Xvfb [path in $XVFB or the repo's visual-worker vendor], dbus-run-session,
#        /usr/libexec/at-spi-bus-launcher, /usr/bin/python3 with PyGObject + Atspi + Gtk3 typelibs, cargo)
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"; crate="$(cd "$here/../.." && pwd)"
XVFB="${XVFB:-$(command -v Xvfb || true)}"
[ -x "$XVFB" ] || XVFB="$crate/../visual-worker/vendor/usr/bin/Xvfb"
[ -x "$XVFB" ] || { echo "Xvfb not found (set XVFB=...)"; exit 2; }
DNUM="${DNUM:-77}"
export CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-$crate/target}"
inner() {
  "$XVFB" ":$DNUM" -screen 0 800x600x24 -nolisten tcp -xkbdir /usr/share/X11/xkb >/dev/null 2>&1 & X=$!
  trap 'kill $X ${A:-} ${B:-} ${L:-} 2>/dev/null || true' EXIT
  sleep 1
  /usr/libexec/at-spi-bus-launcher --launch-immediately >/dev/null 2>&1 & L=$!
  sleep 1
  DISPLAY=":$DNUM" GTK_A11Y=atspi GIO_USE_VFS=local /usr/bin/python3 "$here/test_app.py" >/dev/null 2>&1 & A=$!
  DISPLAY=":$DNUM" GTK_A11Y=atspi GIO_USE_VFS=local /usr/bin/python3 "$here/test_app.py" docket-other-app >/dev/null 2>&1 & B=$!
  sleep 3
  env -u DBUS_SESSION_BUS_ADDRESS DOCKET_COMPUTER_DISPOSABLE=1 DOCKET_COMPUTER_DISPLAY=":$DNUM" DOCKET_COMPUTER_DBUS="$DBUS_SESSION_BUS_ADDRESS" DOCKET_COMPUTER_APPS=docket-test-app \
    cargo test --offline --test linux_real -- --ignored --nocapture --test-threads=1
}
export -f inner 2>/dev/null || true
unset DISPLAY WAYLAND_DISPLAY
exec dbus-run-session -- bash -c "$(declare -f inner); here='$here'; crate='$crate'; XVFB='$XVFB'; DNUM='$DNUM'; cd '$crate'; inner"
