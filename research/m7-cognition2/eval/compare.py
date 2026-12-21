"""python3 compare.py capture            -> inputs.jsonl (no model; one scratch daemon)
   python3 compare.py run NAME BACKEND MODEL REASONING CATEGORY [ids]  -> NAME.jsonl (one generation per case)"""
import hashlib, http.client, json, os, pathlib, sys, time

HERE = pathlib.Path(__file__).parent
S = pathlib.Path("/tmp/claude-1000/s/143831081481/scratchpad/m7/eval")
sys.path.insert(0, str(HERE.parent.parent / "m65-cognition"))
os.environ.setdefault("M65_SCRATCH", str(S))
from cases import CASES, R


def gate(method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", 11599, timeout=1000)
    c.request(method, path, json.dumps(body) if body is not None else None)
    r = c.getresponse()
    return r.status, json.loads(r.read())


def capture():
    from world import World
    import subprocess
    w = World("capture", cognition=True)
    # The same service again with the workspace; the library is already imported.
    sh = str(HERE.parents[2] / "app/kernel.sh")
    subprocess.run([sh, "stop", *w.args], env=w.env, check=True, capture_output=True)
    subprocess.run([sh, "start", *w.args, "--actions", "--mail", "--web", "--workspace"], env=w.env, check=True, capture_output=True)
    out = []
    for c in CASES:
        gate("POST", "/__mode", {"real": False, "category": None})
        for said, reading in c["setup"]:
            gate("POST", "/__script", {"replies": [json.dumps(reading)]})
            w.say(c["id"], said)
        cap = S / "capture.jsonl"
        before = len(cap.read_text().splitlines()) if cap.exists() else 0
        gate("POST", "/__script", {"replies": [json.dumps(R("chat", text="ok"))]})
        w.say(c["id"], c["said"])
        rows = [json.loads(l) for l in (S / "capture.jsonl").read_text().splitlines()[before:]]
        body = next(r["body"] for r in rows if r["planner"])
        out.append({"id": c["id"], "body": body})
    w.stop()
    (HERE / "inputs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in out))
    print(len(out), "inputs", hashlib.sha256((HERE / "inputs.jsonl").read_bytes()).hexdigest())


def score(case, content):
    try:
        v = json.loads(content)
        goal = v["goal"]
    except (ValueError, KeyError, TypeError):
        return None, False, False
    words = " ".join(str(v.get(k, "")) for k in ("item", "property", "value", "text")).lower()
    return goal, goal in case["goals"], all(any(x in words for x in g) for g in case["has"])


def run(name, backend, model, reasoning, category, ids=""):
    inputs = {r["id"]: r["body"] for r in map(json.loads, (HERE / "inputs.jsonl").read_text().splitlines())}
    cases = [c for c in CASES if not ids or c["id"] in ids.split(",")]
    with open(HERE / f"{name}.jsonl", "a") as f:
        for c in cases:
            gate("POST", "/__mode", {"real": True, "category": category, "backend": backend, "upstream_model": model, "reasoning": reasoning})
            t = time.time()
            body = {**inputs[c["id"]], "model": model, "stream": False}
            if backend == "ollama" and model.startswith("gpt-oss"):
                # This model cannot switch reasoning off; "low" is its least, and it needs room for it.
                body.update(think="low", options={**body["options"], "num_predict": 2500})
            status, v = gate("POST", "/api/chat", body)
            content = (v.get("message") or {}).get("content", "") if status == 200 else ""
            goal, goal_ok, keeps = score(c, content)
            row = {"id": c["id"], "status": status, "goal": goal, "goal_ok": goal_ok, "entities_ok": keeps, "ok": goal_ok and keeps,
                   "s": round(time.time() - t, 2), "prompt_tokens": v.get("prompt_eval_count"), "output_tokens": v.get("eval_count"), "content": content, "error": v.get("error")}
            f.write(json.dumps(row) + "\n")
            f.flush()
            print(c["id"], "ok" if row["ok"] else "FAIL", goal, row["s"], row["error"] or "")


if __name__ == "__main__":
    capture() if sys.argv[1] == "capture" else run(*sys.argv[2:])
