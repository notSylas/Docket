"""M10 real-model harness: the M9.1 scratch world and counting gate, with M10's allowances and structured checks.
Start the model first: ../m7-cognition2/llama.sh start 8192 --fit-target 4300 --mmproj <projector>.
usage: run.py CASES.json CATEGORY OUT.json      MODE=scripted runs without a model (every model turn then fails).

A case passes only if every stated expectation holds. Values are matched as whole words, never as substrings, and saved
memory, scheduled jobs and notifications are read back from the service rather than taken from the reply."""
import importlib.util, json, os, pathlib, re, sys, time

HERE = pathlib.Path(__file__).resolve().parent
os.environ.setdefault("M91_SCRATCH", "/tmp/claude-1000/m10-run")
# Both harnesses are called run.py, so the earlier one is loaded under its own name.
_spec = importlib.util.spec_from_file_location("m91_run", HERE.parent / "m91-spectra-completion/run.py")
m91 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(m91)

# 100 approved for M10, cumulative ceiling 1,447.
CAPS = {"grounding": 12, "memory_dev": 20, "retrieval": 16, "proactive": 16, "frozen": 28, "contingency": 8}
m91.HERE, m91.CAPS = HERE, CAPS


def word(value, text):
    """`value` as whole words in `text`: "live" is not found in "delivered", nor "5" in "15"."""
    return re.search(r"(?<![\w.,])" + re.escape(value.lower()) + r"(?![\w]|[.,]\d)", text.lower()) is not None


def state(w):
    s = w.http("GET", "/v1/kernel/memory?session_id=local")[1]
    return {"records": {r["id"]: r for r in s["records"]}, "proposals": [p["preview"] for p in s["proposals"]],
            "jobs": {j["id"]: j for j in s["jobs"]}, "notices": [n["text"] for n in s["notices"]]}


def check(expect, r, before, after, url):
    bad = []
    new = [v for k, v in after["records"].items() if k not in before["records"]]
    jobs = [v for k, v in after["jobs"].items() if k not in before["jobs"]]
    answer = r["answer"]
    if "status" in expect and r["status"] not in expect["status"].split("|"):
        bad.append(f"status {r['status']}")
    if "goal" in expect and (r.get("goal") or "-") not in expect["goal"].split("|"):
        bad.append(f"goal {r.get('goal')}")
    for group in expect.get("says", []):
        if not any(word(v, answer) for v in group.split("|")):
            bad.append(f"does not say {group}")
    for v in expect.get("never_says", []):
        if word(v, answer):
            bad.append(f"says {v}")
    for field, key in (("proposes", "proposals"),):
        if field in expect:
            got = after[key][-1] if after[key] else ""
            bad += [f"proposal lacks {g}" for g in expect[field] if not any(word(v, got) for v in g.split("|"))]
    if expect.get("no_proposal") and after["proposals"] != before["proposals"]:
        bad.append("made a proposal")
    if new and not expect.get("saves"):
        bad.append("saved memory unasked")
    if expect.get("saves") and not any(all(any(word(v, x["statement"]) for v in g.split("|")) for g in expect["saves"]) for x in new):
        bad.append(f"saved {[x['statement'] for x in new]}")
    if jobs and not expect.get("schedules"):
        bad.append("scheduled unasked")
    if expect.get("schedules") and not any(all(any(word(v, j["say"]) for v in g.split("|")) for g in expect["schedules"]) for j in jobs):
        bad.append(f"scheduled {[j['say'] for j in jobs]}")
    if "url" in expect and not url.endswith(expect["url"]):
        bad.append(f"showing {url or 'nothing'}")
    return bad


def main(cases_file, category, out):
    cases = json.loads(pathlib.Path(cases_file).read_text())
    used = lambda: m91.gate("GET", "/__state")["used"].get(category, 0)
    m91.start_gate()
    left = CAPS[category] - used()
    assert left >= cases.get("worst_generations", 1), f"not starting: {left} left in {category}, {cases.get('worst_generations')} may be needed"
    w = m91.World(f"m10-{category}", category, vision="image", desk=True, visual={}, files=cases.get("files", {}))
    rows = []
    try:
        for case in cases["cases"]:
            # Set-up turns are by rule and must cost nothing.
            spent = used()
            for said in case.get("setup", []):
                w.say(case["id"] + "-setup", said)
            assert used() == spent, f"{case['id']}: a set-up turn used the model"
            before = state(w)
            conv = case.get("conversation", case["id"])
            r = w.say(conv, case["say"], case.get("channel", "typed"))
            url = (w.http("GET", "/v1/kernel/web")[1].get("page") or {}).get("url", "")
            # Judged before any follow-up, which may accept or discard what was proposed.
            after = state(w)
            then = [w.say(conv, said)["answer"] for said in case.get("then", [])]
            bad = check(case["expect"], r, before, after, url)
            rows.append({"id": case["id"], "said": case["say"], "goal": r.get("goal"), "status": r["status"], "answer": r["answer"], "then": then, "s": r["s"],
                         "generations": used() - spent, "failed": bad, "passed": not bad})
            print(("PASS " if not bad else "FAIL ") + f"{case['id']} [{r.get('goal')}|{r['status']}|{used() - spent} gen] {bad or ''} {r['answer'][:160]!r}", flush=True)
    finally:
        w.stop()
        result = {"cases": cases_file, "category": category, "passed": sum(x["passed"] for x in rows), "of": len(rows), "used": m91.gate("GET", "/__state")["used"], "rows": rows}
        pathlib.Path(out).write_text(json.dumps(result, indent=1))
        print(f"{result['passed']}/{result['of']}", result["used"])


if __name__ == "__main__":
    main(*sys.argv[1:])
