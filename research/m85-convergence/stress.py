"""Bounded stress of the task supervisor with a scripted model (no generation). Real daemon, real fixtures.
  MODE=scripted python3 stress.py [CYCLES]     -> stress.json"""
import json, os, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from run import HERE, World, gate

assert os.environ.get("MODE") == "scripted", "run with MODE=scripted"
CYCLES = int(sys.argv[1]) if len(sys.argv) > 1 else 150
os.environ["KERNEL_APPROVAL_TTL_S"] = "15"
w = World("stress", "contingency")
res = {"cycles": CYCLES}


def pid():
    return int((w.data / ".kernel/docketd.pid").read_text())


def usage():
    status = dict(l.split(":", 1) for l in open(f"/proc/{pid()}/status"))
    size = sum(p.stat().st_size for p in (w.data / ".kernel/records").rglob("*") if p.is_file())
    return {"fds": len(os.listdir(f"/proc/{pid()}/fd")), "rss_kib": int(status["VmRSS"].split()[0]), "threads": int(status["Threads"]), "records_bytes": size}


def ask(conv="s1", name="Ember"):
    gate("POST", "/__script", {"replies": [json.dumps({"gist": "g", "goal": "task_report", "item": name, "property": "", "replaces": False, "text": "", "value": ""})]})
    return w.say(conv, f"put together a report on {name} from my files")


def newest():
    return max(w.tasks()["tasks"], key=lambda t: t["number"])


def cancel(t):
    return w.http("POST", f"/v1/kernel/work/{t['id']}/cancel")


def counts():
    out = {}
    for t in w.tasks()["tasks"]:
        out[t["state"]] = out.get(t["state"], 0) + 1
    return out


def waiting_actions():
    return sum(a["state"] == "awaiting_approval" for a in w.actions())


try:
    res["start"] = usage()
    release, samples, bad = [], [], []
    t0 = time.time()
    for i in range(CYCLES):
        ask(f"s{i % 4}")
        t = newest() if i % 4 == 0 else max((x for x in w.http("GET", f"/v1/kernel/work?session_id=local")[1]["tasks"]), key=lambda x: x["number"])
        if i % 2 == 0:  # every other one is cancelled while waiting for approval, the rest as soon as they exist
            t = w.until(t["number"], ("waiting_approval", "failed"), 30)
            if t["state"] == "failed":
                bad.append(t["error"])
        c0 = time.time()
        cancel(t)
        w.until(t["number"], ("cancelled", "failed", "completed"), 30)
        release.append(time.time() - c0)
        if i % 25 == 24:
            samples.append(usage())
    release.sort()
    res["cancel_cycle"] = {"seconds": round(time.time() - t0, 1), "release_ms_median": round(release[len(release) // 2] * 1000), "release_ms_p95": round(release[int(len(release) * .95)] * 1000),
                           "release_ms_max": round(release[-1] * 1000), "failed_tasks": bad[:3], "states": counts(), "approvals_left_waiting": waiting_actions(), "usage": samples}
    res["report_written_by_cancelled_tasks"] = w.disk("reports/Ember-report.md") is not None

    # Queue exhaustion.
    answers = [ask("q", "Ember")["answer"] for _ in range(1)]
    for name in ["Atlas", "Ember"] * 6:
        answers.append(ask("q", name)["answer"])
    time.sleep(3)
    res["queue"] = {"asked": len(answers), "open": w.tasks()["resources"]["tasks_open"], "states": counts(), "last_answer": answers[-1][:200], "resources": w.tasks()["resources"]}

    # Many readers at once.
    with ThreadPoolExecutor(32) as pool:
        t0 = time.time()
        codes = list(pool.map(lambda _: w.http("GET", "/v1/kernel/work")[0], range(500)))
    res["reads"] = {"count": len(codes), "ok": codes.count(200), "seconds": round(time.time() - t0, 2)}

    # Restart with work open.
    before = {t["number"]: t["state"] for t in w.tasks()["tasks"] if t["state"] not in ("cancelled", "completed", "failed")}
    w.stop()
    flags = ["--actions", "--mail", "--web", "--site", "studio", "--workspace"]
    r = subprocess.run([w.sh, "start", *w.args, *flags], env=w.env, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    time.sleep(3)
    after = {t["number"]: t["state"] for t in w.tasks()["tasks"] if t["number"] in before}
    res["restart"] = {"before": sorted(before.values()), "after": sorted(after.values()), "approvals_left_waiting": waiting_actions()}

    # An approval that is left to run out (15 s here).
    cancel_all = [cancel(t) for t in w.tasks()["tasks"] if t["can"]["cancel"]]
    ask("x", "Ember")
    t = w.until(newest()["number"], ("waiting_approval", "failed"), 30)
    res["window_ms"] = max((a["expires_in_ms"] for a in w.actions() if a["state"] == "awaiting_approval"), default=None)
    state = w.until(t["number"], ("failed", "completed", "cancelled"), 30)
    res["expiry"] = {"cancelled_first": len(cancel_all), "was": t["state"], "now": state["state"], "error": state["error"], "written": w.disk("reports/Ember-report.md") is not None}
    res["end"] = usage()
    res["open_at_end"] = w.tasks()["resources"]["tasks_open"]
finally:
    w.stop()
    left = subprocess.run(["pgrep", "-af", str(w.data)], capture_output=True, text=True).stdout.split("\n")
    res["processes_left_after_stop"] = [l for l in left if l and "pgrep" not in l]
    res["generations_counted"] = gate("GET", "/__state")["used"]
    (HERE / "stress.json").write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))
