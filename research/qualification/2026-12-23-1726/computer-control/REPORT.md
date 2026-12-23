# Computer control: real Linux backend (linux-atspi)

No model or Ollama call was made. Ledger unchanged.

## Status levels
| Level | State |
|---|---|
| Implemented | `services/computer-control/src/linux_atspi.rs` + `helper/atspi_helper.py`, wired as `DOCKET_KERNEL_COMPUTER=linux-atspi` in `crates/docketd/src/kernel/computer.rs` |
| Deterministic tested | mock backend unchanged: crate 63 + 2 tests, `crates/docketd/tests/computer.rs` 7, plus 3 new unit tests (config gates, helper-output parsing, unsupported/revoked) |
| Real tested (disposable) | 6 acceptance tests against a real GTK3 app on a private Xvfb, private dbus session, private AT-SPI bus: 6/6 pass (`tests/real/run.sh`) |
| Human verified | NO |
| Production ready | NO. Disabled by default; disposable display only |

## Environment findings
- Session: X11, `DISPLAY=:0`, `XDG_SESSION_TYPE=x11`. No Wayland display.
- Not on PATH: Xvfb, xdotool, at-spi-bus-launcher (it is at `/usr/libexec`), xvfb-run. Present: dbus-daemon/dbus-run-session, `/usr/libexec/at-spi-bus-launcher`, `at-spi2-registryd`, Xephyr.
- The repo's vendored Xvfb (`Docket/services/visual-worker/vendor/usr/bin/Xvfb`) runs with `-xkbdir /usr/share/X11/xkb`. It is untracked in this worktree, so set `XVFB=`.
- The venv python has no PyGObject; **`/usr/bin/python3` (3.12.3) has PyGObject, Atspi-2.0, Gtk-3.0, Gtk-4.0 typelibs**. This corrects the earlier report ("no PyGObject").
- Rust: offline registry has `zbus 5.19`, `x11rb 0.13.2`, `zvariant`; **no `atspi` crate**. Nothing was downloaded. Because of that, and to avoid adding async/zbus to the crate, the backend calls a fixed Python/Atspi helper. Moving to a pure-Rust `atspi` crate is a later option (would need a small crates.io fetch).
- Tk is not installed (no tkinter).

## Design
- Accessibility actions only (AT-SPI `Action`, `EditableText`, `Component.grab_focus`, `Selection`). **No XTEST, no synthetic pointer or keyboard events.** Works the same under Wayland-style restrictions because nothing is injected.
- Helper: embedded script run as `python3 -I -c <script> observe|perform`, JSON on stdin/stdout, cleared environment containing only the disposable `DISPLAY` and bus address, 10 s timeout, 4 MiB output cap. Not a general command channel.
- Config gates (all fail closed, `LinuxConfig::validate`): `DOCKET_COMPUTER_DISPOSABLE=1`; `DOCKET_COMPUTER_DISPLAY` = `:N`, N >= 10, not the ambient `DISPLAY`; `DOCKET_COMPUTER_DBUS` given and not the ambient `DBUS_SESSION_BUS_ADDRESS`; optional `DOCKET_COMPUTER_APPS` observation allow-list; `DOCKET_COMPUTER_PYTHON` (default `/usr/bin/python3`). The user's display `:0` and session bus are refused by construction.
- Safety kept from the existing crate: whole-batch validation, approval bound to batch digest, revalidation before each input, post-condition verification, key allow-list. In addition the helper re-resolves the node and refuses when role or name changed (second stale-target guard), refuses password fields, non-visible or insensitive targets, typing into an unfocused or non-editable field.
- Revocation: `Computer::deselect` now calls `Provider::revoke`; the backend refuses all input (`session revoked`) until the next `select`. Observation stays possible so windows can be listed again.

## Operations
| Operation | Real status |
|---|---|
| Window inspection, element discovery (role, name, states, bounds, text; secret values withheld) | real, verified |
| Click (AT-SPI action click/press/activate/toggle) incl. checkbox | real, verified |
| Focus, type text (EditableText insert), select item | focus/type/click verified; select_item implemented, not exercised |
| Scroll | implemented via `Component.scroll_to`; GTK3 refuses (explicit error, honest); not verified working |
| Verification after state change | real, verified (label text changed to `saved:hello`) |
| Revocation | real, verified |
| Key | refused: would be synthetic keyboard injection |
| Double click | refused: unsupported |
| Target highlighting | NOT implemented (bounds are returned; an overlay would need compositor cooperation) |

## Acceptance results (real, disposable)
`tests/real/run.sh`: observe/discovery with password field hidden; approved focus+type+check+click batch Completed with every step revalidated, performed, verified; unapproved batch refused with no state change; password field refused; stale identity refused by helper; unfocused typing refused; keys/double click refused; revocation blocks input; scroll reports toolkit refusal. 6 passed. No processes left behind.

## Owner acceptance procedure
1. Prereqs: `/usr/bin/python3` with PyGObject+Atspi+Gtk3 typelibs, `/usr/libexec/at-spi-bus-launcher`, dbus-run-session, an Xvfb binary (`XVFB=/path/Xvfb`), cargo.
2. `cd services/computer-control && XVFB=<Xvfb> CARGO_TARGET_DIR=<dir> tests/real/run.sh` and expect 6 passed.
3. Manual (disposable only): start Xvfb `:77`, `dbus-run-session`, `at-spi-bus-launcher --launch-immediately`, `GTK_A11Y=atspi python3 tests/real/test_app.py` on `:77`; start docketd with `DOCKET_KERNEL_COMPUTER=linux-atspi DOCKET_COMPUTER_DISPOSABLE=1 DOCKET_COMPUTER_DISPLAY=:77 DOCKET_COMPUTER_DBUS=<that bus> DOCKET_COMPUTER_APPS=docket-test-app`, select the window, propose a batch, confirm that nothing happens before approval and that Deselect stops input.
4. Negative: start with `DOCKET_COMPUTER_DISPLAY=:0` and confirm the daemon refuses to start.
5. Not covered and needs human/hardware sign-off: any real application, Wayland session, real scroll, highlighting overlay, multi-monitor coordinates.

## Residual risks
- Per-call helper process (about 0.1 to 0.3 s each); node ids are child-index paths, so reordering is caught only by the role+name identity guards.
- Python/PyGObject is a runtime prerequisite and is not in the Linux package.
- Test app is GTK3; Qt, Electron and browser accessibility behaviour is untested.
