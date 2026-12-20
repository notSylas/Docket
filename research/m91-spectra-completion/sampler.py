"""Memory, swap and fault sampling while something runs (assignment sections 19 to 21). Reads /proc and /sys only.
usage as a module: s = Sampler("out.json"); s.start(); s.mark("phase"); ...; s.stop()   or: sampler.py  (one snapshot)"""
import glob, json, os, threading, time

GROUPS = {"llama-server": "llama-server", "docketd": "/docketd", "worker": "alpha/worker.py", "browser": "headless_shell", "browser-adapter": "browser/worker.py",
          "ocr": "ocr.py", "xvfb": "Xvfb", "viewer": "records.py", "viewer-adapter": "desk.py", "desktop-app": "docket-app", "ollama": "ollama", "voice": "docket-voice-rd"}


def fields(path):
    out = {}
    for line in open(path):
        k, _, v = line.partition(":" if ":" in line else " ")
        v = v.split()
        if v and v[0].isdigit():
            out[k.strip()] = int(v[0])
    return out


def processes():
    out = {}
    for d in glob.glob("/proc/[0-9]*"):
        try:
            cmd = open(d + "/cmdline", "rb").read().replace(b"\0", b" ").decode("utf-8", "replace")
            group = next((g for g, key in GROUPS.items() if key in cmd.split(" -- ")[-1] and not cmd.startswith("bwrap")), None)
            if not group:
                continue
            r = fields(d + "/smaps_rollup")
            g = out.setdefault(group, {"n": 0, "rss_mb": 0, "pss_mb": 0, "swap_mb": 0, "majflt": 0})
            g["n"] += 1
            for name, key in (("rss_mb", "Rss"), ("pss_mb", "Pss"), ("swap_mb", "Swap")):
                g[name] += r.get(key, 0) // 1024
            g["majflt"] += int(open(d + "/stat").read().rsplit(") ", 1)[1].split()[9])
        except (OSError, ValueError, IndexError):
            pass
    return out


def snapshot():
    m, v = fields("/proc/meminfo"), fields("/proc/vmstat")
    vram = [int(open(p).read()) for p in glob.glob("/sys/class/drm/card*/device/mem_info_vram_used")]
    gtt = [int(open(p).read()) for p in glob.glob("/sys/class/drm/card*/device/mem_info_gtt_used")]
    return {"t": round(time.time(), 2), "available_mb": m["MemAvailable"] // 1024, "total_mb": m["MemTotal"] // 1024,
            "swap_total_mb": m["SwapTotal"] // 1024, "swap_used_mb": (m["SwapTotal"] - m["SwapFree"]) // 1024,
            "pswpin": v["pswpin"], "pswpout": v["pswpout"], "pgmajfault": v["pgmajfault"],
            "vram_mb": max(vram, default=0) // 2**20, "gtt_mb": max(gtt, default=0) // 2**20, "processes": processes()}


class Sampler:
    def __init__(self, path, every=1.0):
        self.path, self.every, self.rows, self.phase, self.done = path, every, [], "before", threading.Event()

    def take(self):
        self.rows.append({"phase": self.phase, **snapshot()})

    def loop(self):
        while not self.done.wait(self.every):
            self.take()

    def start(self):
        self.take()
        self.thread = threading.Thread(target=self.loop, daemon=True)
        self.thread.start()

    def mark(self, phase):
        self.take()
        self.phase = phase
        self.take()

    def stop(self):
        self.done.set()
        self.thread.join()
        self.take()
        phases = {}
        for r in self.rows:
            phases.setdefault(r["phase"], []).append(r)
        summary = {}
        for name, rs in phases.items():
            groups = {g for r in rs for g in r["processes"]}
            summary[name] = {"seconds": round(rs[-1]["t"] - rs[0]["t"], 1), "available_mb_min": min(r["available_mb"] for r in rs),
                             "swap_used_mb": [rs[0]["swap_used_mb"], rs[-1]["swap_used_mb"]], "vram_mb_max": max(r["vram_mb"] for r in rs), "gtt_mb_max": max(r["gtt_mb"] for r in rs),
                             "swapped_in_pages": rs[-1]["pswpin"] - rs[0]["pswpin"], "swapped_out_pages": rs[-1]["pswpout"] - rs[0]["pswpout"],
                             "major_faults": rs[-1]["pgmajfault"] - rs[0]["pgmajfault"],
                             "peak": {g: {k: max(r["processes"].get(g, {}).get(k, 0) for r in rs) for k in ("rss_mb", "pss_mb", "swap_mb")} for g in sorted(groups)}}
        json.dump({"summary": summary, "samples": self.rows}, open(self.path, "w"))
        return summary


if __name__ == "__main__":
    s = snapshot()
    print(json.dumps(s, indent=1))
