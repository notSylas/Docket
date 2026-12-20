"""Latency per request category and memory use per component, on the experimental model. Run with the model server
freshly started, so the first request is the cold one. usage: perf.py LOAD_SECONDS"""
import json, os, pathlib, sys, time

import run
from run import m91


def vram():
    for card in pathlib.Path("/sys/class/drm").glob("card*/device/mem_info_vram_used"):
        return round(int(card.read_text()) / 1024**3, 2)


def meminfo():
    m = {l.split(":")[0]: int(l.split()[1]) for l in open("/proc/meminfo")}
    return {"ram_available_gb": round(m["MemAvailable"] / 1024**2, 1), "swap_used_gb": round((m["SwapTotal"] - m["SwapFree"]) / 1024**2, 2)}


def processes(data):
    """Resident memory of everything that serves this product, grouped by what it is."""
    groups = {"service": "release/docketd", "document worker": "alpha/worker.py", "browser": "app/browser", "private display": "Xvfb",
              "record viewer": "record", "model server (Qwen4)": "docket-m7-llama/bin/llama-server", "Ollama (embeddings)": "ollama"}
    out = {}
    for p in pathlib.Path("/proc").glob("[0-9]*"):
        try:
            cmd = (p / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
            rss = int((p / "status").read_text().split("VmRSS:")[1].split()[0]) / 1024
        except (OSError, IndexError):
            continue
        for name, mark in groups.items():
            if mark in cmd:
                out[name] = round(out.get(name, 0) + rss)
                break
    return out


res = {"model_load_s": float(sys.argv[1]), "before_start": {"vram_gb": vram(), **meminfo()}}
t = time.time()
w = run.Product("perf", "voice_perf")
res["start_s"] = round(time.time() - t, 1)
res["after_start"] = {"vram_gb": vram(), **meminfo(), "rss_mb": processes(w.data)}
rows = []


def ask(category, conv, said):
    r = w.say(conv, said, "typed")
    rows.append({"category": category, "said": said, "s": r.get("s"), "status": r.get("status"), "goal": r.get("goal"), "answer": str(r.get("answer"))[:200]})
    print(f"{category:24} {r.get('s')}s [{r.get('goal')}|{r.get('status')}] {str(r.get('answer'))[:90]!r}", flush=True)
    return r


try:
    ask("general, first (cold)", "a", "why does bread go stale faster in the fridge?")
    ask("general, warm", "a", "and how would you slow that down?")
    ask("general, warm", "a2", "give me three uses for leftover rice")
    ask("document", "b", "according to the supplier agreement, what is the deposit?")
    ask("document, follow-up", "b", "who signs it off?")
    ask("memory command", "c", "remember that the Juniper audit is on 9 February")
    ask("memory command", "c", "save it")
    ask("memory by meaning", "c2", "when are the auditors due?")
    ask("mail", "d", "is anyone waiting on me for something?")
    ask("browser", "e", "open the browser and show me the Delta project")
    t = time.time()
    ask("task acknowledgement", "f", "put together a report on Cedar from my files")
    end = time.time() + 120
    while time.time() < end and not ((w.newest_task() or {}).get("state") in run.WAITING):
        time.sleep(0.2)
    rows.append({"category": "task until ready to approve", "s": round(time.time() - t, 2), "status": (w.newest_task() or {}).get("state")})
    ask("record viewer", "g", "open the crane record in the record viewer")
    ask("picture question", "g", "is there anything on it a visitor should be careful about?")
    res["after_use"] = {"vram_gb": vram(), **meminfo(), "rss_mb": processes(w.data)}
    pid = int((w.data / ".kernel/docketd.pid").read_text())
    ticks = lambda: sum(int(x) for x in pathlib.Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[11:13])
    a = ticks()
    time.sleep(10)
    res["idle_service_cpu_percent"] = round((ticks() - a) / os.sysconf("SC_CLK_TCK") * 10, 2)
finally:
    t = time.time()
    w.stop()
    res["stop_s"] = round(time.time() - t, 2)
    res["after_stop"] = {"vram_gb": vram(), **meminfo()}
    res["rows"], res["generations"] = rows, m91.gate("GET", "/__state")["used"]
    (run.HERE / "perf.json").write_text(json.dumps(res, indent=1))
    print({k: v for k, v in res.items() if k != "rows"})
