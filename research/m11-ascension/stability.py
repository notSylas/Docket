"""Lifecycle, long session, partial failure and backup/recovery through the real launcher, with no language model.
usage: stability.py [OUT.json]      (KERNEL_CAP=0 and the scripted gate: no generation can happen)"""
import json, os, pathlib, shutil, subprocess, sys, tarfile, time

os.environ["MODE"] = "scripted"
os.environ["KERNEL_CAP"] = "0"
import run
from run import m91

CYCLES, ROUNDS = 8, 60
out = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else run.HERE / "stability.json")
res = {}


def pids():
    """Processes that belong to this data folder, found by their own command line or environment."""
    found = []
    for p in pathlib.Path("/proc").glob("[0-9]*"):
        try:
            text = (p / "cmdline").read_bytes() + (p / "environ").read_bytes()
        except OSError:
            continue
        if str(w.data).encode() in text and int(p.name) not in (os.getpid(), os.getppid()):
            found.append(f"{p.name} {(p / 'cmdline').read_bytes()[:80]!r}")
    return found


def daemon():
    pid = int((w.data / ".kernel/docketd.pid").read_text())
    status = pathlib.Path(f"/proc/{pid}/status").read_text()
    rss = int(status.split("VmRSS:")[1].split()[0]) / 1024
    records = w.data / ".kernel/records"
    return {"rss_mb": round(rss, 1), "fds": len(os.listdir(f"/proc/{pid}/fd")), "threads": int(status.split("Threads:")[1].split()[0]),
            "records_kb": round(sum(f.stat().st_size for f in records.rglob("*") if f.is_file()) / 1024, 1)}


def saved():
    return [r["statement"] for r in run.m10.state(w)["records"].values() if r["current"]]


w = run.Product("stability", "contingency")
try:
    # Repeated start and stop: how long each takes and whether anything is left behind.
    cycles = []
    for _ in range(CYCLES):
        t = time.time()
        w.stop()
        stop_s = time.time() - t
        left = pids()
        w.start()
        cycles.append({"stop_s": round(stop_s, 2), "start_s": w.started_s, "left_after_stop": left, "socket": (w.data / ".kernel/d.sock").exists()})
    res["cycles"] = cycles
    print("cycles", CYCLES, "left behind:", sum(len(c["left_after_stop"]) for c in cycles), "start_s", [c["start_s"] for c in cycles])

    # A long session of memory, reminder and conversation work that needs no model.
    samples, failed = [daemon()], 0
    for i in range(ROUNDS):
        conv = f"s{i}"
        for said in (f"Remember that crate {i} is stored on shelf {i + 3}.", "Yes, save it.", f"What do you remember about crate {i}?",
                     f"Forget that crate {i} is stored on shelf {i + 3}.", "Yes, forget it."):
            r = w.say(conv, said, "typed")
            failed += r.get("status") in ("failed", None)
        code, _ = w.http("GET", "/v1/kernel/conversations")
        failed += code != 200
        if i % 15 == 14:
            samples.append(daemon())
            print("after", i + 1, "rounds", samples[-1], "failed", failed, flush=True)
    res["long_session"] = {"rounds": ROUNDS, "turns": ROUNDS * 5, "failed_turns": failed, "samples": samples, "current_after": len(saved())}

    # Backup, loss, restore.
    w.say("backup", "Remember that the spare key for the Kestrel shed hangs by the back door.", "typed")
    w.say("backup", "Yes, save it.", "typed")
    before = saved()
    w.stop()
    archive = run.SCRATCH / "backup.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(w.data, arcname="data", filter=lambda m: None if m.name.endswith("d.sock") else m)
    with tarfile.open(archive) as tar:
        plain = any(b"Kestrel" in tar.extractfile(m).read() for m in tar.getmembers() if m.isfile() and "/.kernel/records/" in f"/{m.name}")
    shutil.rmtree(w.data)
    with tarfile.open(archive) as tar:
        tar.extractall(run.SCRATCH / "restore", filter="data")
    (run.SCRATCH / "restore/data").rename(w.data)
    w.start()
    after = saved()
    res["backup"] = {"saved_before": len(before), "restored": before == after and any("Kestrel" in s for s in after), "plaintext_record_in_backup": plain,
                     "archive_kb": round(archive.stat().st_size / 1024)}
    w.stop()

    # A start that fails must leave nothing running: the sealed data with a key that cannot be had, then the wrong key.
    failures = {}
    for name, key in (("no_key", "false"), ("wrong_key", "printf " + "0" * 64)):
        r = subprocess.run([w.sh, "start", "--demo", "--encrypt", "--no-app", "--data", str(w.data)], env=dict(w.env, KERNEL_KEY_CMD=key), capture_output=True, text=True)
        time.sleep(1)
        failures[name] = {"refused": r.returncode != 0, "said": (r.stderr or r.stdout).strip().splitlines()[-3:], "left": pids()}
    res["failed_starts"] = failures
    w.start()
    res["after_failed_starts_intact"] = saved() == after
    print("backup", res["backup"], "\nfailed starts", json.dumps(failures, indent=1), "\nintact", res["after_failed_starts_intact"])
finally:
    w.stop()
    res["left_at_end"] = pids()
    res["generations_used"] = m91.gate("GET", "/__state")["used"]
    out.write_text(json.dumps(res, indent=1))
    print("left at end", res["left_at_end"], res["generations_used"])
