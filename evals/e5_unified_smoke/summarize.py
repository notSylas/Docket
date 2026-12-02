"""Keyword pre-grade and summary of WORK/raw.jsonl. The final correctness judgement is a manual / AI read of each
answer against the reference answer in spec.json; this only reports what can be checked mechanically.

Usage: summarize.py WORK
"""
import json
import re
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).parent


def norm(text):
    return re.sub(r"[\s,]+", " ", (text or "").lower().replace(",", ""))


def keyword_ok(answer, expect):
    a = norm(answer)
    return all(any(norm(alt) in a for alt in alts) for alts in expect) if expect else None


def main(work):
    spec = {q["id"]: q for q in json.loads((HERE / "spec.json").read_text())["questions"]}
    rows = [json.loads(line) for line in (work / "raw.jsonl").read_text().splitlines()]
    out = {}
    for config in ("default", "unified"):
        mine = [r for r in rows if r["config"] == config]
        times = [r["seconds"] for r in mine]
        per = {}
        for r in mine:
            q = spec[r["id"]]
            answer = r.get("answer") or ""
            cited = " ".join(c["text"] for c in r.get("citations", []))
            docs = {c["document"] for c in r.get("citations", [])}
            u = r.get("unified") or {}
            per[r["id"]] = {
                "group": q["group"], "kind": q["kind"], "abstained": r.get("abstained"), "error": r.get("error"),
                "keyword_ok": keyword_ok(answer, q["expect"]), "cited_text_has_key": keyword_ok(cited, q["expect"]),
                "citations": len(r.get("citations", [])), "cited_documents": len(docs), "seconds": r["seconds"],
                "route": u.get("route"), "executed": u.get("executed"), "coverage": (u.get("coverage") or {}).get("found"),
                "required": (u.get("coverage") or {}).get("required"), "retry": (u.get("coverage") or {}).get("retry_used"),
                "table": (r.get("table_query") or {}).get("status"),
            }
        out[config] = {"median_s": statistics.median(times), "max_s": max(times), "n": len(times), "per_question": per}
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
