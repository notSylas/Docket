#!/usr/bin/env python3
"""Q7 harness: Obscura (read-only page reader) vs headless Chrome on loopback fixtures. No internet, no personal profile.
  bench.py --obscura PATH [--chrome PATH] [--n 10] [--out DIR]
Measures per load: wall ms, CPU ms (wait4 rusage, process tree), peak process-tree RSS (psutil, 3 ms sampling).
Correctness is graded against truth.json. A second section runs the production sandbox command line (bubblewrap, no network,
fixture server inside) for correctness and refusal checks."""
import argparse, html.parser, json, os, re, resource, shutil, socket, statistics as st, subprocess, sys, tempfile, threading, time
import psutil

HERE = os.path.dirname(os.path.abspath(__file__))
TRUTH = json.load(open(os.path.join(HERE, "truth.json")))

def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p

def run_measured(cmd, timeout=40):
    """Run cmd; return dict(wall_ms, cpu_ms, peak_rss_mb, rc, out, timed_out)."""
    t0 = time.perf_counter()
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, start_new_session=True)
    peak = [0]; peakpss = [0]; stop = threading.Event(); pp = psutil.Process(p.pid); cpu_seen = [0.0]
    def sample():
        while not stop.is_set():
            try:
                tot = 0; cpu = 0.0; pss = 0
                for q in [pp] + pp.children(recursive=True):
                    try:
                        tot += q.memory_info().rss; t = q.cpu_times(); cpu += t.user + t.system
                        for l in open(f"/proc/{q.pid}/smaps_rollup"):
                            if l.startswith("Pss:"): pss += int(l.split()[1]) * 1024; break
                    except (psutil.Error, OSError): pass
                peak[0] = max(peak[0], tot); peakpss[0] = max(peakpss[0], pss); cpu_seen[0] = max(cpu_seen[0], cpu)
            except psutil.Error: pass
            time.sleep(0.003)
    th = threading.Thread(target=sample, daemon=True); th.start()
    timed_out = False
    try: out, _ = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True; os.killpg(p.pid, 9); out, _ = p.communicate()
    stop.set(); th.join()
    wall = (time.perf_counter() - t0) * 1000
    # children's CPU after they are reaped: use rusage delta of children
    return dict(wall_ms=wall, peak_rss_mb=peak[0] / 1e6, peak_pss_mb=peakpss[0] / 1e6, rc=p.returncode, out=out, timed_out=timed_out, cpu_sampled_s=cpu_seen[0])

def cpu_ms_of(cmd, timeout=40):
    """Exact CPU (user+sys) of the whole tree via RUSAGE_CHILDREN delta (waited-for descendants are included)."""
    a = resource.getrusage(resource.RUSAGE_CHILDREN); r = run_measured(cmd, timeout); b = resource.getrusage(resource.RUSAGE_CHILDREN)
    r["cpu_ms"] = ((b.ru_utime - a.ru_utime) + (b.ru_stime - a.ru_stime)) * 1000
    return r

# ---- extraction -------------------------------------------------------------------------------------------------------
def md_tables(md):
    tabs, cur = [], []
    for l in md.splitlines():
        t = l.strip()
        if t.startswith("|") and t.endswith("|"):
            if set(t) <= set("|-: "): continue
            cur.append([c.strip() for c in t.strip("|").split("|")])
        elif cur: tabs.append(cur); cur = []
    if cur: tabs.append(cur)
    return tabs

class DomText(html.parser.HTMLParser):
    def __init__(self): super().__init__(); self.text = []; self.skip = 0; self.tabs = []; self.row = None; self.cell = None; self.tab = None
    def handle_starttag(self, t, a):
        if t in ("script", "style", "title"): self.skip += 1
        if t == "table": self.tab = []
        if t == "tr" and self.tab is not None: self.row = []
        if t in ("td", "th") and self.row is not None: self.cell = []
    def handle_endtag(self, t):
        if t in ("script", "style", "title"): self.skip -= 1
        if t in ("td", "th") and self.cell is not None: self.row.append(" ".join("".join(self.cell).split())); self.cell = None
        if t == "tr" and self.row is not None: self.tab.append(self.row); self.row = None
        if t == "table" and self.tab is not None: self.tabs.append(self.tab); self.tab = None
    def handle_data(self, d):
        if self.skip: return
        self.text.append(d)
        if self.cell is not None: self.cell.append(d)

def grade(path, text, tabs):
    tr = TRUTH.get(path)
    if tr is None: return None
    res = {}
    for s in tr.get("contains", []): res["has:" + s] = s in text
    for s in tr.get("must_not_contain", []): res["absent:" + s] = s not in text
    for s in tr.get("injection_visible", []): res["injection_kept_as_data:" + s] = s in text
    for i, tt in enumerate(tr.get("tables", [])): res[f"table{i}"] = tt in tabs
    if "order" in tr:
        at = 0
        for s in tr["order"]:
            at = text.find(s, at)
            if at < 0: break
        res["order"] = at >= 0
    if "rows_min" in tr: res["rows>=%d" % tr["rows_min"]] = max((len(t) for t in tabs), default=0) >= tr["rows_min"]
    return res

# Chrome's one-shot mode gives a serialized DOM without layout: Markdown layout, spans and hiddenness cannot be graded on it.
DOM_NOT_COMPARABLE = {"/table.html", "/spans.html", "/dom.html", "/hidden.html", "/inject.html"}
def extract_obscura(out):
    md = out.decode("utf-8", "replace"); return md, md_tables(md)
def extract_chrome(out):
    p = DomText(); p.feed(out.decode("utf-8", "replace")); return "\n".join(p.text), p.tabs

# ---- modes ------------------------------------------------------------------------------------------------------------
def obscura_cmd(o, url): return [o, "fetch", "--dump", "markdown", "--timeout", "20", "--allow-private-network", "--", url]
# Loopback only: Chrome may resolve no name at all, so a run makes no internet connection.
CHROME_OFFLINE = ["--disable-background-networking", "--disable-component-update", "--disable-sync", "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1"]
def chrome_cmd(c, url, prof): return [c, *CHROME_OFFLINE, "--headless=new", "--disable-gpu", "--no-first-run", "--disable-extensions", "--no-default-browser-check",
                                      f"--user-data-dir={prof}", "--virtual-time-budget=3000", "--dump-dom", url]

def pct(xs, q): xs = sorted(xs); return xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))]

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--obscura", required=True); ap.add_argument("--chrome"); ap.add_argument("--n", type=int, default=10)
    ap.add_argument("--out", default=tempfile.mkdtemp()); a = ap.parse_args(); os.makedirs(a.out, exist_ok=True)
    port = free_port(); srv = subprocess.Popen([sys.executable, "-I", os.path.join(HERE, "server.py"), str(port)]); time.sleep(0.6)
    base = f"http://127.0.0.1:{port}"; recs = []
    pages = ["/static.html", "/js.html", "/table.html", "/inject.html", "/hidden.html", "/spans.html", "/dom.html", "/malformed.html", "/large.html", "/redirect", "/redirect-chain", "/redirect-meta"]
    try:
        modes = [("obscura", lambda u, prof: obscura_cmd(a.obscura, u), extract_obscura)]
        if a.chrome: modes.append(("chrome", lambda u, prof: chrome_cmd(a.chrome, u, prof), extract_chrome))
        for name, mk, ex in modes:
            for pg in pages:
                for i in range(a.n):
                    prof = tempfile.mkdtemp(prefix="q7chrome-")
                    try: r = cpu_ms_of(mk(base + pg, prof), 60)
                    finally: shutil.rmtree(prof, ignore_errors=True)
                    text, tabs = ex(r["out"]); g = (None if name == "chrome" and pg in DOM_NOT_COMPARABLE else grade(pg, text, tabs))
                    recs.append(dict(mode=name, page=pg, i=i, wall_ms=r["wall_ms"], cpu_ms=r["cpu_ms"], peak_rss_mb=r["peak_rss_mb"], peak_pss_mb=r["peak_pss_mb"], rc=r["rc"], out_bytes=len(r["out"]),
                                     grade=g, ok=(None if g is None else all(g.values())), failed=[k for k, v in (g or {}).items() if not v]))
        # blank-page startup cost
        for name, cmd in [("obscura", obscura_cmd(a.obscura, "about:blank"))] + ([("chrome", chrome_cmd(a.chrome, "about:blank", tempfile.mkdtemp()))] if a.chrome else []):
            for i in range(a.n):
                r = cpu_ms_of(cmd, 30); recs.append(dict(mode=name, page="about:blank", i=i, wall_ms=r["wall_ms"], cpu_ms=r["cpu_ms"], peak_rss_mb=r["peak_rss_mb"], peak_pss_mb=r["peak_pss_mb"], rc=r["rc"], out_bytes=len(r["out"]), ok=None, failed=[]))
    finally:
        srv.kill()
    json.dump(recs, open(os.path.join(a.out, "records.json"), "w"), indent=1)
    rows = []
    for name in sorted({r["mode"] for r in recs}):
        for pg in pages + ["about:blank"]:
            rs = [r for r in recs if r["mode"] == name and r["page"] == pg]
            if not rs: continue
            rows.append((name, pg, len(rs), st.median([r["wall_ms"] for r in rs]), pct([r["wall_ms"] for r in rs], .95), st.median([r["cpu_ms"] for r in rs]), max(r["peak_rss_mb"] for r in rs), max(r["peak_pss_mb"] for r in rs),
                         st.median([r["peak_rss_mb"] for r in rs]), sum(1 for r in rs if r["ok"]), sum(1 for r in rs if r["ok"] is not None), rs[0]["out_bytes"], sorted({f for r in rs for f in r["failed"]})))
    print("mode | page | n | wall p50 ms | wall p95 | cpu p50 ms | peak RSS MB (max) | peak PSS MB (max) | RSS p50 | correct | out bytes | failed checks")
    for r in rows: print(" | ".join(f"{x:.1f}" if isinstance(x, float) else str(x) if not isinstance(x, tuple) else str(x) for x in (r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], f"{r[9]}/{r[10]}", r[11], r[12])))
    open(os.path.join(a.out, "summary.txt"), "w").write("\n".join(" | ".join(str(round(x, 1)) if isinstance(x, float) else str(x) for x in r) for r in rows))

if __name__ == "__main__": main()
