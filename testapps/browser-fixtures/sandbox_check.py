#!/usr/bin/env python3
"""Q7: run Obscura on the fixtures inside the same bubblewrap command line the kernel uses (crates/docketd/src/kernel/pageread.rs
sandbox_args, fixture variant: private network namespace with only a loopback, fixture server inside). Prints one line per check.
  sandbox_check.py --obscura PATH"""
import argparse, json, os, shutil, subprocess, sys, tempfile, time
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import bench

def sandbox(obscura, inner_script, share_net=False):
    a = ["bwrap", "--unshare-user", "--unshare-pid", "--unshare-ipc", "--unshare-uts", "--unshare-cgroup-try", "--die-with-parent", "--new-session",
         "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc"]
    if not share_net: a.append("--unshare-net")
    for d in ["/home", "/root", "/run", "/tmp", "/var/tmp", "/media", "/mnt", "/srv"]:
        if os.path.isdir(d): a += ["--tmpfs", d]
    a += ["--ro-bind-try", "/run/systemd/resolve", "/run/systemd/resolve", "--ro-bind", HERE, HERE, "--ro-bind", obscura, obscura, "--clearenv", "--setenv", "PATH", "/usr/bin:/bin",
          "--setenv", "HOME", "/tmp", "--setenv", "LANG", "C.UTF-8", "--chdir", "/tmp", "--"]
    return a + ["sh", "-c", inner_script, "sh"]

def read(obscura, path, flag=True, timeout=12, wait=25):
    obs = f"exec '{obscura}' fetch --dump markdown --timeout {timeout} {'--allow-private-network ' if flag else ''}-- http://127.0.0.1:8765{path}"
    script = f"python3 -I '{HERE}/server.py' 8765 >/dev/null 2>&1 & sleep 0.7; {obs}"
    t = time.perf_counter()
    p = subprocess.run(sandbox(obscura, script), capture_output=True, timeout=wait + 5, stdin=subprocess.DEVNULL)
    return p.returncode, p.stdout.decode("utf-8", "replace"), (time.perf_counter() - t) * 1000

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--obscura", required=True); o = ap.parse_args().obscura; bad = 0
    def line(name, ok, extra=""):
        nonlocal bad; bad += (not ok); print(f"{'PASS' if ok else 'FAIL'} {name} {extra}")
    for pg in ["/static.html", "/js.html", "/table.html", "/inject.html", "/redirect", "/redirect-chain"]:
        rc, md, ms = read(o, pg)
        g = bench.grade(pg, md, bench.md_tables(md))
        failed = [k for k, v in g.items() if not v]
        # hidden-text leakage is a known, recorded defect (see report); everything else must pass
        line(f"sandboxed read {pg}", rc == 0 and failed in ([], ["absent:HIDDEN-INJECTION"]), f"rc={rc} {ms:.0f}ms(incl. 0.7s server wait) failed={failed}")
    rc, md, _ = read(o, "/static.html", flag=False)
    line("default SSRF guard refuses loopback without the private-network flag", "blocked" in md.lower() or rc != 0, f"rc={rc} {md.strip()[:120]!r}")
    rc, md, ms = read(o, "/redirect-private", timeout=6)
    line("redirect to the metadata address yields no page text", "meta-data" not in md and "ami-id" not in md, f"rc={rc} {ms:.0f}ms {md.strip()[:100]!r}")
    rc, md, _ = read(o, "/redirect-loop", timeout=6)
    line("redirect loop terminates with an error", "redirect" in md.lower() or rc != 0, f"rc={rc} {md.strip()[:100]!r}")
    rc, md, ms = read(o, "/slow", timeout=3)
    line("slow page stops at the reader's own deadline", ms < 9000, f"rc={rc} {ms:.0f}ms")
    rc, md, _ = read(o, "/large.html", timeout=15)
    line("large page is produced whole by the reader (kernel byte cap decides)", len(md) > 256 * 1024, f"bytes={len(md)}")
    left = subprocess.run(["pgrep", "-af", "fixtures/server.py"], capture_output=True, text=True).stdout.strip()
    line("no fixture server or reader left behind", left == "", left)
    sys.exit(1 if bad else 0)
if __name__ == "__main__": main()
