"""Process-tree measurements from /proc for processes this run started."""
import glob, os, pathlib, threading, time

TICK = os.sysconf("SC_CLK_TCK")


def table():
    out = {}
    for d in os.listdir("/proc"):
        if d.isdigit():
            try:
                stat = pathlib.Path(f"/proc/{d}/stat").read_text()
            except OSError:
                continue
            f = stat[stat.rindex(")") + 2:].split()
            out[int(d)] = dict(ppid=int(f[1]), state=f[0], pgrp=int(f[2]), cpu=(int(f[11]) + int(f[12])) / TICK,
                               rss=int(f[21]) * os.sysconf("SC_PAGE_SIZE"))
    return out


def tree(root, procs=None):
    """root and all its live descendants."""
    procs = procs or table()
    found, grew = {root} & set(procs), True
    while grew:
        grew = False
        for pid, p in procs.items():
            if pid not in found and p["ppid"] in found and p["state"] != "Z":
                found.add(pid)
                grew = True
    return found


def alive(pids):
    procs = table()
    return {p for p in pids if p in procs and procs[p]["state"] != "Z"}


def vram():
    total = 0
    paths = glob.glob("/sys/class/drm/card*/device/mem_info_vram_used")
    for p in paths:
        total += int(pathlib.Path(p).read_text())
    return total if paths else None


class Sampler:
    """Peak resident memory (sum over the tree; shared pages counted once per process), CPU seconds and peak VRAM."""

    def __init__(self, root, period=0.1):
        self.root, self.period = root, period
        self.peak_rss, self.peak_vram, self.cpu_by_pid, self.seen = 0, vram(), {}, set()
        self.base_vram = self.peak_vram
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        while not self._stop.is_set():
            procs = table()
            pids = tree(self.root, procs)
            self.seen |= pids
            self.peak_rss = max(self.peak_rss, sum(procs[p]["rss"] for p in pids))
            for p in pids:
                self.cpu_by_pid[p] = max(self.cpu_by_pid.get(p, 0), procs[p]["cpu"])
            v = vram()
            if v is not None:
                self.peak_vram = max(self.peak_vram, v)
            time.sleep(self.period)

    def stop(self):
        self._stop.set()
        self.thread.join()
        return self

    @property
    def cpu_seconds(self):
        return sum(self.cpu_by_pid.values())
