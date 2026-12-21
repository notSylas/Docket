"""Every 2 s: PSS and CPU of the process trees whose command line contains argv[1], plus GPU busy and VRAM."""
import glob, json, os, sys, time
mark, out, secs = sys.argv[1], sys.argv[2], int(sys.argv[3])
HZ = os.sysconf("SC_CLK_TCK")
def procs():
    r = {}
    for d in glob.glob("/proc/[0-9]*"):
        try:
            pid = int(d[6:]); st = open(d + "/stat").read(); f = st[st.rindex(")") + 2:].split()
            r[pid] = (int(f[1]), int(f[11]) + int(f[12]), open(d + "/cmdline", "rb").read().replace(b"\0", b" ").decode(errors="replace"))
        except OSError: pass
    return r
def kind(c):
    for k, m in (("speech", "docket-voice-rd"), ("speech_helpers", "voice-rd/"), ("browser", "chrome"), ("adapter", "worker.py --session"), ("playwright_driver", "playwright/driver"), ("sandbox", "bwrap"), ("kernel", "docketd "), ("documents", "docket.interfaces.worker")):
        if m in c: return k
    return "other"
prev, start = {}, time.time()
with open(out, "w") as fh:
    while time.time() - start < secs:
        p = procs(); mine = {i for i, v in p.items() if mark in v[2] and i != os.getpid() and "sample.py" not in v[2]}
        grew = True
        while grew:
            more = {i for i, v in p.items() if v[0] in mine} - mine; grew = bool(more); mine |= more
        row = {"t": round(time.time() - start, 1), "pss_mb": {}, "cpu_pct": {}}
        for i in mine:
            k = kind(p[i][2]); 
            try: pss = next(int(l.split()[1]) for l in open(f"/proc/{i}/smaps_rollup") if l.startswith("Pss:"))
            except (OSError, StopIteration): pss = 0
            row["pss_mb"][k] = round(row["pss_mb"].get(k, 0) + pss / 1024, 1)
            if i in prev: row["cpu_pct"][k] = round(row["cpu_pct"].get(k, 0) + (p[i][1] - prev[i]) / HZ / 2 * 100, 1)
        prev = {i: v[1] for i, v in p.items()}
        row["gpu"] = [[int(open(c + "/gpu_busy_percent").read()), int(open(c + "/mem_info_vram_used").read()) >> 20] for c in sorted(glob.glob("/sys/class/drm/card?/device")) if os.path.exists(c + "/gpu_busy_percent")]
        fh.write(json.dumps(row) + "\n"); fh.flush(); time.sleep(2)
