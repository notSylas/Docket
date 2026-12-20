"""Sample the machine every half second until killed:  python3 sample.py OUT.jsonl"""
import glob, json, sys, time

def num(path):
    try:
        return int(open(path).read().split()[0])
    except OSError:
        return 0

card = max(glob.glob("/sys/class/drm/card*/device/mem_info_vram_total"), key=num).rsplit("/", 1)[0]
models = "nvme1n1"

def mem():
    return {l.split(":")[0]: int(l.split()[1]) // 1024 for l in open("/proc/meminfo")}

def cpu():
    v = [int(x) for x in open("/proc/stat").readline().split()[1:]]
    return sum(v) - v[3] - v[4], sum(v)

def read_mb():
    for l in open("/proc/diskstats"):
        f = l.split()
        if f[2] == models:
            return int(f[5]) // 2048
    return 0

last, out = cpu(), open(sys.argv[1], "a")
while True:
    time.sleep(0.5)
    now, m = cpu(), mem()
    out.write(json.dumps({"t": round(time.time(), 1), "vram_mib": num(f"{card}/mem_info_vram_used") >> 20, "vram_total_mib": num(f"{card}/mem_info_vram_total") >> 20,
                          "gpu_busy": num(f"{card}/gpu_busy_percent"), "ram_available_mib": m["MemAvailable"], "swap_used_mib": m["SwapTotal"] - m["SwapFree"],
                          "cpu_pct": round(100 * (now[0] - last[0]) / max(1, now[1] - last[1])), "ssd_read_mib_total": read_mb()}) + "\n")
    out.flush()
    last = now
