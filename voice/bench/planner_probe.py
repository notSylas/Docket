"""The 42 public development questions, typed, straight to docketd on the SCRATCH library; one arm per daemon.
  planner_probe.py ARM        (ARM: defaults | table_recovery)      planner_probe.py compare"""
import json, os, pathlib, subprocess, sys, time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
from docket_parity import graded
from kivon.gateway import upstream_json

ARMS = {"defaults": [], "table_recovery": ["TABLE_RECOVERY", "TABLE_COMBINE", "TABLE_SOURCE_BOUND"]}
OUT = ROOT / "results"


def turns(history):
    if not history:
        return []
    if isinstance(history[0], dict) and "question" in history[0]:
        return [{"question": h["question"], "answer": h.get("answer", "")} for h in history]
    if isinstance(history[0], dict):  # role/content messages
        return [{"question": a["content"], "answer": b["content"]} for a, b in zip(history[::2], history[1::2])]
    return [{"question": q, "answer": a} for q, a in history]


def run(arm):
    sock = ROOT / "data/planner.sock"
    env = {k: v for k, v in os.environ.items() if not k.startswith("DOCKET_")}
    env.update(DOCKET_DATA_DIR=str(ROOT / "data/scratch-library"), DOCKET_SOCKET=str(sock), DOCKET_NO_HISTORY="1", HF_HUB_OFFLINE="1",
               PYTHONPATH=str(ROOT.parent / "document-worker/src"), DOCKET_WORKER_CMD=f"{ROOT.parent}/document-worker/.venv/bin/docket worker",
               **{f"DOCKET_{f}": "true" for f in ARMS[arm]})
    sock.unlink(missing_ok=True)
    with open(ROOT / f"data/planner-{arm}.log", "w") as log:
        daemon = subprocess.Popen([ROOT / "build/docketd-target/release/docketd"], env=env, stdout=log, stderr=log)
        try:
            for _ in range(200):
                if sock.exists():
                    break
                time.sleep(0.1)
            time.sleep(3)
            rows = []
            for c in json.loads((ROOT / "data/parity/cases.json").read_text()):
                body = {"question": c["question"], **({"history": turns(c["history"])} if c.get("history") else {})}
                t = time.perf_counter()
                try:
                    res, err = upstream_json(sock, "POST", "/v1/ask", json.dumps(body).encode()), None
                except Exception as e:
                    res, err = None, f"{type(e).__name__}: {e}"[:200]
                rows.append({"id": c["id"], "type": c["type"], "answerable": c["answerable"], "pass": bool(graded(c, res)),
                             "abstained": bool(res and res["abstained"]), "answer": res and res["answer"][:300], "error": err,
                             "s": round(time.perf_counter() - t, 1)})
                print(arm, len(rows), c["id"], rows[-1]["pass"], rows[-1]["s"], flush=True)
                (OUT / f"planner_{arm}.json").write_text(json.dumps(rows, indent=1))
        finally:
            daemon.terminate()
            daemon.wait(timeout=30)


def compare():
    a, b = ({r["id"]: r for r in json.loads((OUT / f"planner_{k}.json").read_text())} for k in ARMS)
    for name, rows in zip(ARMS, (a, b)):
        lat = sorted(r["s"] for r in rows.values())
        wrong = [r["id"] for r in rows.values() if not r["pass"] and not r["abstained"] and "could not be completed" not in (r["answer"] or "")]
        print(f"{name}: pass {sum(r['pass'] for r in rows.values())}/{len(rows)}, refused {sum(r['abstained'] for r in rows.values())}, "
              f"answered and wrong {len(wrong)}, errors {sum(bool(r['error']) for r in rows.values())}, median {lat[len(lat) // 2]}s, "
              f"p95 {lat[int(.95 * (len(lat) - 1))]}s")
        print("   answered and wrong:", wrong)
    print("gained:", [i for i in a if b[i]["pass"] and not a[i]["pass"]])
    print("lost:", [i for i in a if a[i]["pass"] and not b[i]["pass"]])


if __name__ == "__main__":
    compare() if sys.argv[1] == "compare" else run(sys.argv[1])
