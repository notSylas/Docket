"""Latency of the steps that involve no model (section 21): the isolated display from cold, then warm; the picture; OCR."""
import json, pathlib, statistics, subprocess, tempfile, time

REPO = pathlib.Path(__file__).resolve().parents[2]
out = {}
with tempfile.TemporaryDirectory() as d:
    t = time.time()
    p = subprocess.Popen([str(REPO / "app/visual/desk.sh"), d], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    p.stdout.readline()
    out["sandbox_start_ms"] = round((time.time() - t) * 1000)

    def call(op, **args):
        t = time.time()
        p.stdin.write(json.dumps({"id": 1, "op": op, "args": args}) + "\n")
        p.stdin.flush()
        r = json.loads(p.stdout.readline())
        assert r["ok"], r
        return r["result"], (time.time() - t) * 1000

    record = "# Latency Record\nStatus: Open\nDeadline:\n## Figures\nA: 1\nB: 3\n"
    o, out["open_cold_ms"] = call("open", name="l.md", text=record)
    samples = {k: [] for k in ("observe_ms", "capture_ms", "press_and_settle_ms", "type_and_verify_ms", "ocr_ms")}
    for i in range(5):
        o, ms = call("observe"); samples["observe_ms"].append(ms)
        c, ms = call("capture"); samples["capture_ms"].append(ms)
        t = time.time()
        subprocess.run([str(REPO / "app/visual/ocr.sh"), f"{d}/{c['image']}"], capture_output=True, check=True, timeout=60)
        samples["ocr_ms"].append((time.time() - t) * 1000)
        ref = next(e["ref"] for e in o["elements"] if e["name"] == "Comment")
        o, ms = call("fill", ref=ref, value=f"note {i}"); samples["type_and_verify_ms"].append(ms)
        ref = next(e["ref"] for e in o["elements"] if e["name"] == "Show history")
        o, ms = call("click", ref=ref, permit=""); samples["press_and_settle_ms"].append(ms)
        if any(e["name"] == "Close" for e in o["elements"]):
            o, _ = call("back")
    call("close")
    p.stdin.close()
    p.wait(10)
out.update({k: {"median": round(statistics.median(v)), "max": round(max(v))} for k, v in samples.items()})
pathlib.Path(__file__).with_name("latency.json").write_text(json.dumps(out, indent=1))
print(json.dumps(out))
