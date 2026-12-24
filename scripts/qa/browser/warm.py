#!/usr/bin/env python3
"""Warm comparison: one long-lived Obscura (`serve`) and one long-lived headless Chrome, both driven over CDP with the
same sequence (Page.navigate, load event, then the SAME Markdown extraction script the product build uses), on the same
loopback pages. Prints JSON records. Loopback only.
  warm.py --obscura BIN --chrome BIN --markdown-js FILE.rs --base URL --pages P,P --n 10"""
import argparse, asyncio, json, os, re, shutil, signal, subprocess, sys, tempfile, time
import psutil, websockets
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "..", "tests", "testapps", "browser-fixtures"))
import bench

def tree_mb(pid):
    total = 0
    try:
        root = psutil.Process(pid)
        for q in [root] + root.children(recursive=True):
            try:
                for line in open(f"/proc/{q.pid}/smaps_rollup"):
                    if line.startswith("Pss:"): total += int(line.split()[1]) * 1024; break
            except (psutil.Error, OSError): pass
    except psutil.Error: pass
    return total / 1e6

async def run(ws_url, script, base, pages, n, pid):
    records = []
    async with websockets.connect(ws_url, max_size=64 << 20) as ws:
        seq, events = 0, []
        async def call(method, params=None, session=None):
            nonlocal seq
            seq += 1; mine = seq
            msg = {"id": mine, "method": method, "params": params or {}}
            if session: msg["sessionId"] = session
            await ws.send(json.dumps(msg))
            while True:
                got = json.loads(await asyncio.wait_for(ws.recv(), 30))
                if got.get("id") == mine:
                    if "error" in got: raise RuntimeError(f"{method}: {got['error']}")
                    return got.get("result", {})
                events.append(got)
        target = (await call("Target.createTarget", {"url": "about:blank"}))["targetId"]
        session = (await call("Target.attachToTarget", {"targetId": target, "flatten": True}))["sessionId"]
        await call("Page.enable", session=session)
        for path in pages:
            for i in range(n + 1):            # the first load of each page is the warm-up and is not recorded
                events.clear()
                start = time.perf_counter()
                await call("Page.navigate", {"url": base + path}, session)
                while not any(e.get("method") == "Page.loadEventFired" for e in events):
                    events.append(json.loads(await asyncio.wait_for(ws.recv(), 30)))
                # pages that fill themselves from fetch() after load are polled until the text stops being a placeholder
                for _ in range(100):
                    out = await call("Runtime.evaluate", {"expression": script, "returnByValue": True}, session)
                    md = out.get("result", {}).get("value") or ""
                    if path != "/js.html" or "Loaded alpha" in md: break
                    await asyncio.sleep(0.01)
                wall = (time.perf_counter() - start) * 1000
                if i == 0: continue
                grade = bench.grade(path, md, bench.md_tables(md))
                records.append(dict(page=path, wall_ms=wall, pss_mb=tree_mb(pid), failed=[k for k, v in (grade or {}).items() if not v]))
    return records

def extraction_script(path):
    text = open(path).read()
    return re.search(r'HTML_TO_MARKDOWN_JS: &str = r#"(.*?)"#;', text, re.S).group(1)

def main():
    ap = argparse.ArgumentParser()
    for a in ("obscura", "chrome", "markdown-js", "base", "pages"): ap.add_argument("--" + a, required=True)
    ap.add_argument("--n", type=int, default=10); a = ap.parse_args()
    script, pages = extraction_script(a.markdown_js), a.pages.split(",")
    result = {}
    for name in ("obscura", "chrome"):
        scratch = tempfile.mkdtemp(prefix="qa-warm-")
        if name == "obscura":
            port = bench.free_port()
            cmd = [a.obscura, "serve", "--port", str(port), "--allow-private-network", "--quiet"]
        else:
            cmd = [a.chrome, *bench.CHROME_OFFLINE, "--headless=new", "--disable-gpu", "--no-first-run", "--disable-extensions",
                   f"--user-data-dir={scratch}", "--remote-debugging-port=0", "about:blank"]
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            if name == "obscura":
                url = f"ws://127.0.0.1:{port}/devtools/browser"
                for _ in range(100):
                    try:
                        with __import__("socket").create_connection(("127.0.0.1", port), 0.1): break
                    except OSError: time.sleep(0.05)
            else:
                active = os.path.join(scratch, "DevToolsActivePort")
                for _ in range(200):
                    if os.path.exists(active) and len(open(active).read().split()) == 2: break
                    time.sleep(0.05)
                port, path = open(active).read().split()
                url = f"ws://127.0.0.1:{port}{path}"
            result[name] = asyncio.run(run(url, script, a.base, pages, a.n, proc.pid))
        finally:
            try: os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError: pass
            proc.wait()
            shutil.rmtree(scratch, ignore_errors=True)
    print(json.dumps(result))

if __name__ == "__main__": main()
