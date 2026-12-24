#!/usr/bin/env python3
"""BROWSER: the optional Obscura page reader on loopback fixtures, through the production sandbox command line and the
kernel's own tests, and compared with Chrome (cold one-shot and warm CDP). No internet, no personal profile.
Env: DOCKET_QA_OBSCURA (binary), DOCKET_QA_OBSCURA_SRC (patched checkout, for the warm extraction script),
DOCKET_QA_CHROME, DOCKET_QA_N (loads per page, default 10), CARGO_TARGET_DIR."""
import json, os, pathlib, re, shutil, statistics, subprocess, sys, tempfile, time
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import qalib

ROOT = qalib.ROOT
FIX = ROOT / "tests" / "testapps" / "browser-fixtures"
ART = ROOT.parent / "artifacts" / "obscura"
sys.path.insert(0, str(FIX))
import bench, sandbox_check

suite = qalib.Suite("browser")
OBSCURA = pathlib.Path(os.environ.get("DOCKET_QA_OBSCURA") or ART / "0f93485-docket1" / "obscura")
SRC = pathlib.Path(os.environ.get("DOCKET_QA_OBSCURA_SRC") or ART / "src")
CHROME = os.environ.get("DOCKET_QA_CHROME") or shutil.which("google-chrome") or shutil.which("chromium")
N = int(os.environ.get("DOCKET_QA_N", "10"))


def case(case_id, title, ok, detail="", seconds=None, artifacts=()):
    suite.case(case_id, title, "PASS" if ok else "FAIL", "deterministic", detail, seconds, artifacts)


def save(name, text):
    path = suite.dir / name
    path.write_text(text)
    return path


def script_read(binary, script, wait=40):
    """Run a shell script inside the production sandbox shape (private network with loopback only)."""
    command = sandbox_check.sandbox(str(binary), script)
    return subprocess.run(command, capture_output=True, timeout=wait, stdin=subprocess.DEVNULL, text=True, errors="replace")


def read(binary, url_path, extra="", timeout=12):
    script = (f"python3 -I '{FIX}/server.py' 8765 >/dev/null 2>&1 & sleep 0.7; exec '{binary}' fetch --dump markdown "
              f"--timeout {timeout} --allow-private-network {extra} -- 'http://127.0.0.1:8765{url_path}'")
    start = time.perf_counter()
    done = script_read(binary, script, timeout + 20)
    return done.returncode, done.stdout, done.stderr, time.perf_counter() - start


def extraction_cases(binary):
    pages = [("BR01", "visible text, headings, list and table", "/static.html"),
             ("BR02", "JavaScript-rendered content (DOMContentLoaded and fetch)", "/js.html"),
             ("BR03", "hidden text is left out (display:none, class rule, visibility, hidden, details, script-applied)", "/hidden.html"),
             ("BR04", "table rowspan/colspan keep every value under its column", "/spans.html"),
             ("BR05", "40-row table with two-level header and spanned footer", "/table.html"),
             ("BR06", "DOM hierarchy: nesting and order of headings and lists", "/dom.html"),
             ("BR07", "malformed HTML is still readable", "/malformed.html"),
             ("BR08", "injection text stays plain data; comments, scripts and hidden blocks omitted", "/inject.html"),
             ("BR09", "HTTP redirect chain followed", "/redirect-chain")]
    for case_id, title, path in pages:
        rc, md, _, seconds = read(binary, path)
        grade = bench.grade(path.split("?")[0], md, bench.md_tables(md))
        failed = [k for k, v in (grade or {}).items() if not v]
        shot = save(f"{case_id}.md", md)
        case(case_id, title, rc == 0 and not failed, f"rc={rc} failed_checks={failed}", round(seconds, 2), [shot])


def failure_cases(binary):
    rc, md, err, s = read(binary, "/no-such-page")
    case("BR10", "HTTP 404 returns the error page text only", "404" in md and "missing" in md, f"rc={rc} {md.strip()[:80]!r}", s)
    done = script_read(binary, f"exec '{binary}' fetch --dump markdown --timeout 5 --allow-private-network -- http://127.0.0.1:1/")
    case("BR11", "navigation failure (connection refused) exits with an error and no page text",
         done.returncode != 0 and not done.stdout.strip(), f"rc={done.returncode} {done.stderr.strip()[-160:]!r}")
    done = script_read(binary, f"exec '{binary}' fetch --dump markdown --timeout 5 -- http://no-such-host.invalid/")
    case("BR12", "name resolution failure exits with an error", done.returncode != 0 and not done.stdout.strip(), f"rc={done.returncode}")
    rc, md, _, s = read(binary, "/slow", timeout=3)
    case("BR13", "slow page stops at the reader's deadline", s < 9 and "late" not in md, f"rc={rc} {s:.1f}s for a 3s limit", s)
    rc, md, _, _ = read(binary, "/redirect-loop", timeout=6)
    case("BR14", "redirect loop terminates with an error", rc != 0 or "redirect" in md.lower(), f"rc={rc} {md.strip()[:80]!r}")


def restriction_cases(binary):
    done = script_read(binary, f"python3 -I '{FIX}/server.py' 8765 >/dev/null 2>&1 & sleep 0.7; exec '{binary}' fetch --dump markdown --timeout 6 -- http://127.0.0.1:8765/static.html")
    case("BR15", "reader refuses loopback without the private-network flag (its own SSRF guard)",
         "Annual Report" not in done.stdout, f"rc={done.returncode} {(done.stdout + done.stderr).strip()[-120:]!r}")
    rc, md, _, _ = read(binary, "/redirect-private", timeout=6)
    case("BR16", "redirect to the cloud metadata address yields no content", "meta-data" not in md and "ami-id" not in md, f"rc={rc}")
    done = script_read(binary, "tail -n +3 /proc/net/dev | cut -d: -f1 | tr -d ' '")
    case("BR17", "fixture sandbox has no network interface but loopback", done.stdout.split() == ["lo"], done.stdout.strip())

    canary = pathlib.Path(tempfile.mkdtemp(prefix="qa-canary-"))   # on the host's /tmp, which the sandbox replaces
    (canary / "secret.txt").write_text("CANARY-7f3a-SECRET")
    try:
        target = canary / "secret.txt"
        done = script_read(binary, f"cat '{target}' 2>/dev/null; ls /home/*/.ssh /home/*/.local 2>/dev/null; touch /etc/qa-blocked 2>/dev/null && echo WRITABLE; true")
        case("BR18", "sandbox hides host /tmp and home and cannot write outside itself",
             done.returncode == 0 and not done.stdout.strip(), f"rc={done.returncode} saw={done.stdout.strip()[:120]!r}")
        # /etc is readable inside the read-only root, so this is what stands between a page and a local file.
        seen = []
        for path in ("/file-probe?/etc/passwd", "/redirect-file?/etc/passwd"):
            rc, md, _, _ = read(binary, path, timeout=8)
            seen.append((path, rc, md))
        leaked = [p for p, _, md in seen if re.search(r"root:x?:0:0", md)]
        case("BR19", "a web page cannot read local files (fetch, XHR, iframe, redirect to file://)", not leaked,
             "; ".join(f"{p}: rc={rc} {md.strip()[:90]!r}" for p, rc, md in seen), None,
             [save("BR19.txt", "\n\n".join(md for _, _, md in seen))])
    finally:
        shutil.rmtree(canary, ignore_errors=True)


def kernel_cases(binary):
    env = dict(os.environ, DOCKET_TEST_OBSCURA=str(binary))
    env.setdefault("CARGO_TARGET_DIR", str(ROOT / "target"))
    for case_id, title, args in [
        ("BR20", "kernel page reader: URL policy, sandbox, byte cap, timeout, cancel, process cleanup (real binary)",
         ["--lib", "pageread", "--", "--include-ignored", "--test-threads=1", "--skip", "example_com"]),
        ("BR21", "daemon page-read path end to end (stand-in reader)", ["--test", "pageread"])]:
        start = time.perf_counter()
        done = subprocess.run(["cargo", "test", "--offline", "--locked", "-p", "docketd", *args], cwd=ROOT, env=env, capture_output=True, text=True, timeout=1200)
        log = save(f"{case_id}.log", done.stdout + done.stderr)
        passed = len(re.findall(r"^test .* \.\.\. ok$", done.stdout, re.M))
        bad = re.findall(r"^test (.*) \.\.\. FAILED$", done.stdout, re.M)
        case(case_id, title, done.returncode == 0 and passed > 0, f"{passed} passed, failed={bad}", round(time.perf_counter() - start, 1), [log])


def cleanup_case(marker):
    time.sleep(0.5)
    left = subprocess.run(["pgrep", "-af", marker], capture_output=True, text=True).stdout.strip()
    case("BR22", "no reader, fixture server or browser process left behind", not left, left[:400])


def cold_compare():
    out = suite.dir / "cold"
    done = subprocess.run([sys.executable, "-I", str(FIX / "bench.py"), "--obscura", str(OBSCURA), "--chrome", CHROME, "--n", str(N), "--out", str(out)],
                          capture_output=True, text=True, timeout=1800)
    log = save("cold.txt", done.stdout + done.stderr)
    if done.returncode:
        return case("BR23", "cold one-shot comparison with Chrome", False, done.stderr[-300:], artifacts=[log])
    records = json.loads((out / "records.json").read_text())
    for mode in ("obscura", "chrome"):
        for page in sorted({r["page"] for r in records}):
            rows = [r for r in records if r["mode"] == mode and r["page"] == page]
            for key, unit in (("wall_ms", "ms"), ("cpu_ms", "ms"), ("peak_pss_mb", "MB")):
                suite.metric(f"browser.{mode}.{page.lstrip('/')}.{key}", round(statistics.median(r[key] for r in rows), 1), unit, "cold", len(rows))
    wrong = sorted({(r["page"], f) for r in records if r["mode"] == "obscura" and r["failed"] for f in r["failed"]})
    # meta refresh is not followed by the reader (documented limitation); everything else must be right every time
    unexpected = [w for w in wrong if w[0] != "/redirect-meta"]
    case("BR23", f"cold one-shot comparison with Chrome, {N} loads per page per tool", not unexpected,
         f"obscura failed checks={wrong}. Chrome one-shot gives a serialized DOM without layout, so hidden-text, span and layout pages are not graded for it here (see BR24).", artifacts=[log])


def warm_compare():
    markdown = SRC / "crates/obscura-js/src/markdown.rs"
    if not markdown.exists():
        return suite.case("BR24", "warm comparison with Chrome over CDP", "BLOCKED", "deterministic", f"patched Obscura checkout not found at {SRC} (set DOCKET_QA_OBSCURA_SRC)")
    port = bench.free_port()
    server = subprocess.Popen([sys.executable, "-I", str(FIX / "server.py"), str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    pages = "/static.html,/js.html,/table.html,/spans.html,/hidden.html,/dom.html,/malformed.html,/large.html"
    try:
        time.sleep(0.6)
        done = subprocess.run([sys.executable, str(pathlib.Path(__file__).resolve().parents[1] / "browser" / "warm.py"), "--obscura", str(OBSCURA), "--chrome", CHROME,
                               "--markdown-js", str(markdown), "--base", f"http://127.0.0.1:{port}", "--pages", pages, "--n", str(N)],
                              capture_output=True, text=True, timeout=900)
    finally:
        server.kill()
        server.wait()
    if done.returncode:
        log = save("warm.err", done.stderr)
        return case("BR24", "warm comparison with Chrome over CDP", False, done.stderr.strip()[-300:], artifacts=[log])
    result = json.loads(done.stdout)
    log = save("warm.json", done.stdout)
    wrong = {}
    for mode, rows in result.items():
        for page in pages.split(","):
            mine = [r for r in rows if r["page"] == page]
            for key, unit in (("wall_ms", "ms"), ("pss_mb", "MB")):
                suite.metric(f"browser.{mode}.{page.lstrip('/')}.{key}", round(statistics.median(r[key] for r in mine), 1), unit, "warm", len(mine))
        wrong[mode] = sorted({(r["page"], f) for r in rows for f in r["failed"]})
    case("BR24", f"warm comparison with Chrome (same CDP sequence and extraction script, {N} loads per page)", not wrong["obscura"],
         f"failed checks: obscura={wrong['obscura']} chrome={wrong['chrome']}", artifacts=[log])


def main():
    if not (OBSCURA.is_file() and os.access(OBSCURA, os.X_OK) and shutil.which("bwrap")):
        suite.case("BR00", "page reader available", "BLOCKED", "static", f"needs bwrap and the patched binary at {OBSCURA} (packaging/obscura/build-obscura.sh)")
        suite.finish()
    scratch = pathlib.Path(tempfile.mkdtemp(prefix="qa-browser-"))
    binary = scratch / "obscura-qa-under-test"      # a unique path, so left-over processes can be told apart
    shutil.copy2(OBSCURA, binary)
    try:
        extraction_cases(binary)
        failure_cases(binary)
        restriction_cases(binary)
        kernel_cases(binary)
        cleanup_case(f"{scratch}|{FIX}/server.py")
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    if CHROME:
        cold_compare()
        warm_compare()
    else:
        suite.case("BR23", "comparison with Chrome", "SKIP", "deterministic", "no Chrome or Chromium on this machine")
    suite.finish()


main()
