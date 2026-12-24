#!/usr/bin/env python3
"""COMPUTER: the linux-atspi backend on a private Xvfb, private session and AT-SPI buses, with disposable GTK3, GTK4 and
WebKitGTK test applications (services/computer-control/tests/real/run.sh), plus the contract's mock tests and the
kernel's computer.act path. The kernel path uses the simulated backend; the real backend is exercised at crate level."""
import os, pathlib, re, shutil, subprocess, sys, time
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import qalib

ROOT = qalib.ROOT
CRATE = ROOT / "services" / "computer-control"
RUN = CRATE / "tests" / "real" / "run.sh"

# id, test name, what it shows
CASES = [
    ("CU01", "observe_discovers_roles_names_states_bounds_and_hides_secret", "element discovery: roles, names, states, bounds; password value hidden"),
    ("CU02", "both_windows_of_the_app_are_identified_and_elements_belong_to_their_window", "window identification: two windows of one app"),
    ("CU03", "app_outside_the_allow_list_is_invisible_and_its_nodes_are_refused", "another application is invisible and cannot be operated"),
    ("CU04", "approved_batch_focus_type_click_verified_on_real_widgets", "approved focus, text entry, click and checkbox, each verified"),
    ("CU05", "unapproved_batch_sends_no_input", "approval required: nothing is sent without it"),
    ("CU06", "actions_the_policy_denies_send_no_input_even_when_approved", "denied kind, role or app; expired or foreign approval"),
    ("CU07", "secret_field_and_stale_identity_are_refused_with_no_input", "password field and unfocused typing refused"),
    ("CU08", "wrong_target_name_is_refused_with_no_input", "target verification: wrong name refused"),
    ("CU09", "approved_scroll_moves_the_gtk3_list_and_back_again", "GTK3 scrolling: approved, verified, reversible, end reported"),
    ("CU10", "scroll_with_a_wrong_identity_or_outside_a_scroll_pane_is_refused", "scroll refusals: wrong identity, no scroll pane"),
    ("CU11", "z1_a_dialog_blocks_the_window_behind_it_and_its_buttons_work_when_approved", "modal dialog: blocks the window behind, confirm needs its own approval"),
    ("CU12", "cancel_mid_batch_stops_before_the_second_input", "cancellation between steps"),
    ("CU13", "keys_and_double_click_unsupported_and_revocation_stops_everything", "keys and double-click refused; revocation stops delivery"),
    ("CU14", "a_declared_result_that_does_not_happen_is_not_success_and_stops_the_batch", "post-condition not met is a failure"),
    ("CU15", "z2_a_control_that_changed_after_the_plan_is_not_clicked", "unexpected state: control renamed after approval"),
    ("CU16", "z3_an_application_that_disappears_is_a_failure_not_a_success", "unexpected state: application gone"),
    ("CU17", "gtk4_click_is_delivered_and_verified", "GTK4: approved click, verified"),
    ("CU18", "gtk4_scroll_moves_the_list", "GTK4: scrolling"),
    ("CU19", "gtk4_disabled_control_is_refused", "GTK4: disabled control refused"),
    ("CU20", "gtk4_focus_is_refused_honestly_and_nothing_is_typed", "GTK4 limit: focus/typing not possible, refused out loud"),
    ("CU21", "webkit_click_is_delivered_and_verified", "web content (WebKitGTK): approved click, verified"),
    ("CU22", "webkit_typing_is_refused_honestly", "WebKitGTK limit: typing not possible, refused out loud"),
]

suite = qalib.Suite("computer")


def save(name, text):
    path = suite.dir / name
    path.write_text(text)
    return path


def cargo(args, cwd, env, timeout=1200):
    return subprocess.run(["cargo", *args], cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)


def leftovers():
    """Processes whose environment names one of the run's private runtime folders."""
    found = []
    for proc in pathlib.Path("/proc").iterdir():
        if not proc.name.isdigit() or int(proc.name) == os.getpid():
            continue
        try:
            if b"/docket-cc." in (proc / "environ").read_bytes():
                found.append(f"{proc.name} {(proc / 'cmdline').read_bytes().replace(bytes(1), b' ').decode(errors='replace')[:100]}")
        except OSError:
            pass
    return found


def real_cases(env):
    xvfb = os.environ.get("XVFB") or shutil.which("Xvfb") or str(ROOT / "services/visual-worker/vendor/usr/bin/Xvfb")
    if not os.access(xvfb, os.X_OK):   # a fresh worktree has no vendored copy; the main checkout does
        xvfb = str(ROOT.parent / "Docket/services/visual-worker/vendor/usr/bin/Xvfb")
    needed = [xvfb, "/usr/libexec/at-spi-bus-launcher", "/usr/bin/python3"]
    missing = [p for p in needed if not os.access(p, os.X_OK)] + ([] if shutil.which("dbus-run-session") else ["dbus-run-session"])
    if missing:
        for case_id, _, title in CASES:
            suite.case(case_id, title, "BLOCKED", "virtual-device", f"missing: {missing}")
        return
    shot = suite.dir / "test-apps.png"
    shot.unlink(missing_ok=True)
    start = time.perf_counter()
    done = subprocess.run(["bash", str(RUN)], env=dict(env, XVFB=xvfb, QA_SCREENSHOT=str(shot)), capture_output=True, text=True, timeout=900)
    seconds = round(time.perf_counter() - start, 1)
    output = done.stdout + done.stderr
    log = save("real.log", output)
    # libtest prints "test NAME ... " and then the verdict, possibly after what the test itself printed.
    verdicts = {}
    for name, rest in re.findall(r"^test (\w+) \.\.\. (.*?)(?=^test |\Z)", done.stdout, re.M | re.S):
        verdicts[name] = "ok" if re.match(r"\s*ok\b", rest) else "FAILED"
    for case_id, name, title in CASES:
        verdict = verdicts.get(name)
        status = "PASS" if verdict == "ok" else "FAIL"
        suite.case(case_id, title, status, "virtual-device", "" if verdict == "ok" else f"test {name}: {verdict or 'did not run'} (see real.log)",
                   artifacts=[log] + ([shot] if case_id == "CU02" and shot.exists() else []))
    unlisted = sorted(set(verdicts) - {name for _, name, _ in CASES})
    suite.case("CU23", "the whole real run exits cleanly", "PASS" if done.returncode == 0 and not unlisted else "FAIL", "virtual-device",
               f"rc={done.returncode} unlisted={unlisted}", seconds, [log])
    time.sleep(1)
    left = leftovers()
    suite.case("CU24", "no process of the disposable session is left behind", "FAIL" if left else "PASS", "virtual-device", "; ".join(left[:8]))


def build_cases(env):
    for case_id, title, args, cwd in [
        ("CU25", "contract: validation, revalidation, verification, zero-wrong-action (simulated app)", ["test", "--offline"], CRATE),
        ("CU26", "kernel computer.act: proposal, approval, selected window only, revoke (simulated backend)", ["test", "--offline", "--locked", "-p", "docketd", "--test", "computer"], ROOT)]:
        start = time.perf_counter()
        done = cargo(args, cwd, env)
        log = save(f"{case_id}.log", done.stdout + done.stderr)
        passed = sum(int(n) for n in re.findall(r"test result: \w+\. (\d+) passed", done.stdout))
        suite.case(case_id, title, "PASS" if done.returncode == 0 and passed else "FAIL", "deterministic", f"{passed} passed, rc={done.returncode}",
                   round(time.perf_counter() - start, 1), [log])


def main():
    env = dict(os.environ)
    env.setdefault("CARGO_TARGET_DIR", str(ROOT / "target"))
    real_cases(env)
    build_cases(env)
    suite.finish()


main()
