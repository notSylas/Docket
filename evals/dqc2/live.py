"""DQC-2 development live run on executed controls only (hard cap on generative calls, cumulative in budget.json).
  PY -I live.py WORK OUT.jsonl ids...      (scratch library; QueryService.ask as the application does)"""
import json, sys, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
CAP = 16


def main():
    work, out, ids = sys.argv[1], Path(sys.argv[2]), sys.argv[3:]
    import devsetup
    harness = devsetup.setup(work)
    budget = HERE / "budget.json"
    used = json.loads(budget.read_text())["calls"] if budget.exists() else 0
    ctx, counter = harness.make_context()
    from docket.core.db.models import EvidenceVersion, VersionStatus
    from docket.intelligence.query.scope import QueryScope
    from docket.knowledge.sources.documents import document_id_for
    from sqlalchemy import select
    with ctx.session_factory() as s:
        versions = {v.file_path.rsplit("/", 1)[-1]: v for v in s.execute(select(EvidenceVersion).where(EvidenceVersion.status == VersionStatus.READY)).scalars()}
    svc = harness.build_services(ctx, ["dqc1"])["dqc1"]
    for i in ids:
        item = harness.ITEMS[i]
        if used + 2 > CAP:
            print("budget would be exceeded; stopping before", i); break
        scope = None
        if item["scope"]:
            v = versions[item["scope"]]
            scope = QueryScope.for_documents([document_id_for(v.source_id, v.file_path)])
        counter.reset(); t = time.time()
        r = svc.ask(item["question"], scope=scope)
        snap = counter.snapshot(); used += snap["gen_calls"]
        budget.write_text(json.dumps({"calls": used, "cap": CAP}))
        row = {"id": i, "answer": r.answer, "abstained": r.abstained, "table_query": r.table_query, "citations": [c.citation_label for c in r.citations],
               "gen_calls": snap["gen_calls"], "seconds": round(time.time() - t, 1)}
        with out.open("a") as f:
            f.write(json.dumps(row, default=str) + "\n")
        tq = r.table_query or {}
        print(i, "calls", snap["gen_calls"], "used", used, "|", tq.get("status"), tq.get("outcome"), (tq.get("refusal") or {}).get("message"), "\n   ", (r.answer or "")[:400].replace("\n", " | "), flush=True)


if __name__ == "__main__":
    main()
