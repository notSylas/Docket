#!/usr/bin/env bash
# Owner acceptance run for the linux-atspi backend. Everything is private: its own Xvfb, dbus session, AT-SPI bus, HOME and
# runtime folder, and disposable test apps (two GTK3 instances, one GTK4, one WebKitGTK page). It never touches DISPLAY=:0,
# the desktop session bus or the desktop's runtime folder.
# Usage: tests/real/run.sh [test binary arguments]   (QA_SCREENSHOT=file.png saves a picture of the private display)
#   needs: Xvfb ($XVFB or the repo's computer-control/visual vendor), dbus-run-session, /usr/libexec/at-spi-bus-launcher,
#   /usr/bin/python3 with PyGObject + Atspi + Gtk3/Gtk4/WebKit2 typelibs, cargo (unless TEST_BIN is a built test binary).
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"; crate="$(cd "$here/../.." && pwd)"; repo="$(cd "$crate/.." && pwd)"
XVFB="${XVFB:-$(command -v Xvfb || true)}"
[ -x "$XVFB" ] || XVFB="$crate/visual/vendor/usr/bin/Xvfb"
[ -x "$XVFB" ] || { echo "Xvfb not found (set XVFB=...)"; exit 2; }
export CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-$crate/target}"
if [ -z "${TEST_BIN:-}" ]; then
  TEST_BIN="$(cargo test --offline --manifest-path "$crate/Cargo.toml" --test linux_real --no-run --message-format=json 2>/dev/null \
    | sed -n 's/.*"executable":"\([^"]*linux_real[^"]*\)".*/\1/p' | tail -1)"
  [ -x "$TEST_BIN" ] || { echo "could not build the test binary"; exit 2; }
fi
DNUM="${DNUM:-77}"; while [ -e "/tmp/.X11-unix/X$DNUM" ] || [ -e "/tmp/.X$DNUM-lock" ]; do DNUM=$((DNUM+1)); done
SCRATCH="$(mktemp -d "${TMPDIR:-/tmp}/docket-cc.XXXXXX")"; trap 'rm -rf "$SCRATCH"' EXIT
mkdir -p "$SCRATCH/home" "$SCRATCH/run"; chmod 700 "$SCRATCH/run"
args=(); [ $# -gt 0 ] && args=("$@")
env -u DISPLAY -u WAYLAND_DISPLAY -u DBUS_SESSION_BUS_ADDRESS -u AT_SPI_BUS_ADDRESS -u XDG_CONFIG_HOME -u XDG_DATA_HOME -u XDG_CACHE_HOME \
  -u XDG_CURRENT_DESKTOP -u SESSION_MANAGER HOME="$SCRATCH/home" XDG_RUNTIME_DIR="$SCRATCH/run" GTK_A11Y=atspi GIO_USE_VFS=local \
  GTK_USE_PORTAL=0 GDK_DEBUG=no-portals GSK_RENDERER=cairo WEBKIT_DISABLE_COMPOSITING_MODE=1 LIBGL_ALWAYS_SOFTWARE=1 \
  dbus-run-session --config-file="$here/session.conf" -- bash -c '
    XVFB="$1"; DNUM="$2"; here="$3"; repo="$4"; TEST_BIN="$5"; log="$6"; shift 6
    pids=()
    trap "kill \${pids[@]} 2>/dev/null || true; wait 2>/dev/null || true" EXIT
    "$XVFB" ":$DNUM" -screen 0 1024x768x24 -nolisten tcp -xkbdir /usr/share/X11/xkb >"$log/xvfb.log" 2>&1 & pids+=($!)
    export DISPLAY=":$DNUM"
    sleep 1
    /usr/libexec/at-spi-bus-launcher --launch-immediately >"$log/atspi.log" 2>&1 & pids+=($!)
    sleep 1
    /usr/bin/python3 "$here/test_app.py" >"$log/gtk3.log" 2>&1 & pids+=($!)
    /usr/bin/python3 "$here/test_app.py" docket-other-app >"$log/other.log" 2>&1 & pids+=($!)
    /usr/bin/python3 "$repo/tests/testapps/computer/gtk4_app.py" >"$log/gtk4.log" 2>&1 & pids+=($!)
    /usr/bin/python3 "$repo/tests/testapps/computer/web_app.py" >"$log/web.log" 2>&1 & pids+=($!)
    sleep 4
    [ -z "${QA_SCREENSHOT:-}" ] || /usr/bin/python3 "$repo/tests/testapps/computer/screenshot.py" "$QA_SCREENSHOT" || true
    export DOCKET_TEST_APP_PID=${pids[2]}
    env -u DISPLAY -u DBUS_SESSION_BUS_ADDRESS DOCKET_COMPUTER_DISPOSABLE=1 DOCKET_COMPUTER_DISPLAY=":$DNUM" DOCKET_COMPUTER_DBUS="$DBUS_SESSION_BUS_ADDRESS" \
      DOCKET_COMPUTER_APPS=docket-test-app "$TEST_BIN" --ignored --nocapture --test-threads=1 "$@"
  ' _ "$XVFB" "$DNUM" "$here" "$repo" "$TEST_BIN" "$SCRATCH" "${args[@]}"
