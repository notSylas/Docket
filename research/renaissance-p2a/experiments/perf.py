"""Window cost, egui against the web window, each on its own daemon with the demo library. Nothing is generated.
usage: perf.py OUT.json      (needs both release builds and the test build from build-shots.sh)"""
import json, os, pathlib, signal, subprocess, sys, time

os.environ["MODE"] = "scripted"
os.environ.setdefault("M11_SCRATCH", "/tmp/claude-1000/renaissance-perf")
HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "research/m11-ascension"))
import run
from run import m91

TICK = os.sysconf("SC_CLK_TCK")
CARD = max(pathlib.Path("/sys/class/drm").glob("card*/device/mem_info_vram_total"), key=lambda p: int(p.read_text())).parent
gib = lambda f: int((CARD / f).read_text()) / 2**20
web_bin = REPO / "app/kivon-ui/src-tauri/target/release/docket-kivon"
shots_bin = REPO / "app/kivon-ui/src-tauri/target/shots/release/docket-kivon"
egui_bin = REPO / "app/target/release/docket-app"


def stat(pid):
    f = open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()
    return int(f[1]), (int(f[11]) + int(f[12])) / TICK  # parent, cpu seconds


def tree(root):
    parents = {}
    for p in pathlib.Path("/proc").glob("[0-9]*"):
        try:
            parents[int(p.name)] = stat(p.name)[0]
        except OSError:
            pass
    found = [root]
    for pid in found:
        found += [c for c, parent in parents.items() if parent == pid]
    return found


def rss(pid):
    try:
        return next(int(l.split()[1]) / 1024 for l in open(f"/proc/{pid}/status") if l.startswith("VmRSS"))
    except (OSError, StopIteration):
        return 0


def cpu(pids):
    total = 0
    for p in pids:
        try:
            total += stat(p)[1]
        except OSError:
            pass
    return total


def x(*args):
    return subprocess.run(["xprop", *args], capture_output=True, text=True).stdout


def window_of(pids):
    """Our window, found by process id only; no other window's title or content is read."""
    for wid in x("-root", "_NET_CLIENT_LIST").split("#")[-1].replace(",", " ").split():
        owner = x("-id", wid, "_NET_WM_PID").split("=")[-1].strip()
        if owner.isdigit() and int(owner) in pids:
            return wid


def vmstat():
    v = dict(l.split() for l in open("/proc/vmstat"))
    return int(v["pswpin"]), int(v["pswpout"])


def sample(root, wid, seconds=12):
    pids = tree(root)
    a, t, busy, vram = cpu(pids), time.time(), [], []
    while time.time() - t < seconds:
        busy.append(int((CARD / "gpu_busy_percent").read_text()))
        vram.append(gib("mem_info_vram_used"))
        time.sleep(1)
    active = x("-root", "_NET_ACTIVE_WINDOW").split()[-1].rstrip(",")
    return {"cpu_percent_of_one_core": round(100 * (cpu(pids) - a) / (time.time() - t), 1), "processes": len(pids),
            "rss_mib": round(sum(map(rss, pids))), "vram_used_mib": round(sorted(vram)[len(vram) // 2]),
            "gpu_busy_percent_whole_card": round(sum(busy) / len(busy)), "focused": int(active, 16) == int(wid, 16)}


def measure(name, ui, binary, script=None, phases=("idle",), launches=3):
    data = run.SCRATCH / name
    env = dict(os.environ, KERNEL_MODEL_ADDR=f"127.0.0.1:{m91.PORT}", KERNEL_MODEL="qwen4", KERNEL_APP_BIN=str(binary))
    env.pop("KERNEL_APPROVAL_TEST", None)
    if script:
        (run.SCRATCH / f"{name}.js").write_text(script)
        env.update(KIVON_SCRIPT=str(run.SCRATCH / f"{name}.js"), KIVON_SHOTS=str(run.SCRATCH), KIVON_SIZE="1440x900")
    docket = str(REPO / "app/docket.sh")
    subprocess.run([docket, "stop", "--data", str(data)], env=env, capture_output=True)
    if data.exists():
        if not (data / ".docket-kernel-scratch").exists():
            raise SystemExit(f"refusing to clear {data}")
        import shutil
        shutil.rmtree(data)
    m91.gate("POST", "/__mode", {"real": False, "category": None})
    r = subprocess.run([docket, "start", "--demo", "--ui", ui, "--no-app", "--data", str(data)], env=env, capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(r.stdout + r.stderr)
    daemon = int((data / ".kernel/docketd.pid").read_text())
    out = {"window_seconds": [], "phases": {}, "left_after_close": 0}
    try:
        for i in range(launches):
            before = set(tree(daemon))
            empty = gib("mem_info_vram_used")
            t = time.time()
            subprocess.run(["curl", "-s", "--unix-socket", str(data / ".kernel/d.sock"), "-X", "POST", "http://localhost/v1/kernel/approver"], capture_output=True)
            wid = None
            while not wid and time.time() - t < 60:
                time.sleep(0.05)
                wid = window_of(set(tree(daemon)) - before)
            if not wid:
                raise SystemExit(f"{name}: no window")
            out["window_seconds"].append(round(time.time() - t, 2))
            root = next(p for p in set(tree(daemon)) - before if stat(p)[0] == daemon)
            time.sleep(4)
            if i == launches - 1:
                out["vram_before_window_mib"] = round(empty)
                for k, phase in enumerate(phases):
                    wait = 4 + 20 * k - (time.time() - t - out["window_seconds"][-1])
                    time.sleep(max(0, wait))
                    out["phases"][phase] = sample(root, wid)
            pids = tree(root)
            for p in reversed(pids):   # only the window this script asked for, and its own children
                try:
                    os.kill(p, signal.SIGTERM)
                except ProcessLookupError:
                    pass
            time.sleep(3)
            out["left_after_close"] += sum(rss(p) > 0 for p in pids)
        out["vram_after_close_mib"] = round(gib("mem_info_vram_used"))
    finally:
        subprocess.run([docket, "stop", "--data", str(data)], env=env, capture_output=True)
    print(name, json.dumps(out), flush=True)
    return out


PHASED = """
addEventListener('DOMContentLoaded', () => {
  setTimeout(() => document.querySelector('[aria-label="Activity"]').click(), 18000);
  setTimeout(() => document.querySelector('[aria-label="Settings"]').click(), 38000);
  setTimeout(() => { const s = document.querySelector('.drawer-content select'); Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set.call(s, 'reduced'); s.dispatchEvent(new Event('change', { bubbles: true })); }, 39000);
  setTimeout(() => document.querySelector('[aria-label="Close panel"]').click(), 40000);
});
"""
m91.start_gate()
result = {"vram_total_mib": round(gib("mem_info_vram_total")), "vram_at_start_mib": round(gib("mem_info_vram_used"))}
paging = vmstat()
result["egui"] = measure("egui", "egui", egui_bin)
result["web"] = measure("web", "web", web_bin)
result["web_phases"] = measure("phases", "web", shots_bin, PHASED, ("home_animated", "activity_panel_open", "reduced_motion"), launches=1)
result["swap_pages_in_out_during_run"] = [b - a for a, b in zip(paging, vmstat())]
result["generations"] = m91.gate("GET", "/__state")["used"]
pathlib.Path(sys.argv[1]).write_text(json.dumps(result, indent=1))
print(json.dumps({k: v for k, v in result.items() if not isinstance(v, dict) or k == "generations"}))
