"""R3 deterministic replay: recorded candidate answers (development cases, exposed) through the current audit. No model call.
Usage: PYTHONPATH=<worktree>/services/document-worker/src python r3_replay.py  (reads the withheld run directories read-only)."""
import json, os, sqlite3, sys
from types import SimpleNamespace as NS
from docket.services import outcome
from docket.services.query import citation_audit, completeness, multisource

KEY = "/home/pc/Desktop/Rajdeep_Dev/qualification-withheld-2026-12-23-1726/key/questions.jsonl"
RUNS = {"cand": "/home/pc/Desktop/Rajdeep_Dev/candidate-recovery-2026-12-24/runs/20261223-201006/",
        "frozen": "/home/pc/Desktop/Rajdeep_Dev/qualification-withheld-2026-12-23-1726/runs/20261223-180907/"}
Q = {json.loads(l)["id"]: json.loads(l) for l in open(KEY)}


def judge(run, i):
    W = RUNS[run]
    db = sqlite3.connect("file:" + W + "data/docket.sqlite3?mode=ro", uri=True)
    d = json.load(open(W + f"raw/{i}.json"))["out"]
    r = d["response"]
    if d.get("kind") == "turn":
        r = r["turn"]
    cited = []
    for c in r.get("citations") or []:
        x = db.execute("select c.id,c.evidence_version_id,c.text,c.heading,s.display_name,c.page_start from chunks c join sources s on s.id=c.source_id where c.id=?", (c["chunk_id"],)).fetchone()
        cited.append(NS(chunk_id=x[0], evidence_version_id=x[1], text=x[2], heading=x[3], source_display_name=c.get("source_display_name") or x[4] or "",
                        location=f"page {x[5]}", citation_label=c["label"]))
    ans = "\n".join(l for l in r["answer"].splitlines() if not l.startswith(("Not established:", "Cited source:")))
    retrieved = []
    seen = set()
    for c in cited:
        for cid, t in db.execute("select id,text from chunks where evidence_version_id=?", (c.evidence_version_id,)):
            if cid not in seen:
                seen.add(cid); retrieved.append((cid, t))
    q = Q[i]["text"]
    rec = citation_audit.audit(ans, cited, allowed_version_ids=None, question=q, retrieved=retrieved)
    gap = multisource.check(q, ans, cited)
    vm = {os.path.basename(p): v for v, p in db.execute("select id,file_path from evidence_versions")}
    names = Q[i]["authorized"]
    groups = [(vm[n],) for n in names if n in vm]
    lab = {c.chunk_id: c.citation_label for c in cited}
    allc = []
    for n in names:
        if n in vm:
            for (cid,) in db.execute("select id from chunks where evidence_version_id=? order by ordinal", (vm[n],)):
                x = db.execute("select c.id,c.evidence_version_id,c.text,c.heading from chunks c where c.id=?", (cid,)).fetchone()
                allc.append(NS(chunk_id=x[0], evidence_version_id=x[1], text=x[2], heading=x[3], source_display_name=n, location="", citation_label=lab.get(cid, "[x]")))
    comp = completeness.check_completeness(q, ans, allc, groups)
    viol = list(rec["violations"]) + ([gap] if gap else [])
    table = {"status": "fallback", "contract": {"numeric": True}} if (r.get("diagnostic_trace") or {}).get("decision", {}).get("table_status") == "fallback" else {}
    res = NS(answer=ans, abstained=False, table_query=table, completeness=comp.metadata() if comp else None,
             answer_checks={"violations": viol, "checked": rec["checked"]})
    return {"id": i, "recorded_outcome": r.get("answer_outcome") or r.get("outcome"), "recorded_violations": r.get("citation_violations"),
            "now_violations": [v["code"] for v in viol], "completeness": comp.status if comp else None, "now_outcome": outcome.classify(res).value}


if __name__ == "__main__":
    out = [judge("cand", i) for i in ["MX02", "MX10", "TV04", "MP10", "LD07"]] + [judge("frozen", i) for i in ["TV09", "MP06"]]
    print(json.dumps(out, indent=1))
