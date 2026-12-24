# Q5 Native Linux computer control report

## Finding
A real backend already existed at baseline 4356b67: `services/computer-control` (`linux_atspi.rs` plus the fixed Python helper `helper/atspi_helper.py`), wired into the kernel as `computer.act` (`crates/docketd/src/kernel/computer.rs`, `DOCKET_KERNEL_COMPUTER=linux-atspi`). It is default off and uses AT-SPI accessibility actions only (no XTEST, no synthetic keyboard or pointer events, no portal bypass). It runs only when `DOCKET_COMPUTER_DISPOSABLE=1` and the display and bus are explicitly named and differ from the ambient ones. This task verified it end to end in a disposable environment and closed test gaps. It did not rebuild it.

## Environment (no system-wide installs)
- Xvfb: vendored at `services/visual-worker/vendor/usr/bin/Xvfb` (not installed system-wide). Xephyr and dbus-run-session are present.
- `/usr/bin/python3` has PyGObject with the Atspi and Gtk3 typelibs, and `/usr/libexec/at-spi-bus-launcher` exists.
- Not present: xdotool, ydotool, tkinter, accerciser. They are not needed, and no Rust AT-SPI crate is vendored (the helper approach avoids one).
- The OpenSky study is in `docs/research/DOCKET_OPENSKY_ARCHITECTURE_RESEARCH.md`. The existing design already follows its permission, revalidation and post-condition pattern.

## Changes in this task
- `tests/real/test_app.py` takes the program name from argv. `tests/real/run.sh` launches a second disposable app, `docket-other-app`, as a non-allow-listed decoy.
- `helper/atspi_helper.py`: scroll now tries the target and then up to 6 ancestors.
- `tests/linux_real.rs` gains three real tests:
  - allow-list: the other app is never observed, and a batch targeting it is refused with zero inputs.
  - wrong target: a mismatched name is refused and no input is sent.
  - cancel mid-batch: cancelling after the first real input stops the batch before the second.

## Verification (automated, disposable Xvfb :77, private dbus, private AT-SPI bus, GTK test app; no human verification)
- `tests/real/run.sh`: 9 of 9 real tests pass. They cover observe, secret-field hiding, approved focus/type/click with post-condition verification, unapproved refusal, stale identity, wrong target, non-allow-listed app, cancel mid-batch, revocation, and key/double-click declared unsupported.
- `cargo test` in `services/computer-control` (mock, adversarial and step hygiene): all pass (63 plus 3 plus 2).
- docketd `--test computer` (fixture-backed kernel path, 7 tests): see the final status in the reply.
- No Xvfb, at-spi or test-app processes were left running. Nothing touched DISPLAY=:0 or the desktop bus.

## Known limits and blockers
- Scroll is not delivered by this toolkit. GTK3 refuses `Component.scroll_to` on a label row or its ancestors, and the backend reports an explicit error rather than a false success. A working scroll would need a scrollbar `Value` interface, or input events, which are deliberately excluded. Status: unsupported on GTK3 and honestly refused.
- Keys and double-click are unsupported by accessibility actions and are refused. Text entry works only on editable text, and password fields are refused.
- Wayland and native desktop applications were not tested, by design. Personal apps are never touched.
- The test suite is `#[ignore]`d by default and needs Xvfb, so it runs through `tests/real/run.sh`. It is not part of plain `cargo test`.
- The result is untested by a human.

## Run
`CARGO_TARGET_DIR=<dir> bash services/computer-control/tests/real/run.sh` (set `XVFB=` if the vendored Xvfb is missing).
