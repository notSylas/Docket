"""Grounding-rule contribution on recorded plans of a DQC-1 run (zero model calls, authorized scratch library only).
  PY -I grounding_replay.py WORK RUNDIR OUT.json
Each recorded planner plan (table_query.plan_raw) is fed to the table path twice with planner_source_grounding OFF and ON (the
other flags as in the candidate); the question's own scope bounds the documents. Replay is NOT independent live qualification."""
import json, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


class Canned:
    def __init__(self, raw):
        self.raw = raw

    def generate(self, **kw):
        return self.raw


def main():
    work, rundir, out = Path(sys.argv[1]).resolve(), Path(sys.argv[2]), Path(sys.argv[3])
    sys.path.insert(0, str(HERE))
    import harness
    harness.setup(work)
    spec = {q["id"]: q for q in json.loads((HERE / "spec.json").read_text())["questions"]}
    rows = [json.loads(l) for l in (rundir / "raw.jsonl").read_text().splitlines() if l.strip()]
    ctx, _ = harness.make_context()
    from docket.core.db.models import EvidenceVersion, VersionStatus
    from docket.intelligence.tables.engine import TableEngine
    from docket.intelligence.tables.query import TableQuery
    from sqlalchemy import select
    with ctx.session_factory() as s:
        vids = {v.file_path.rsplit("/", 1)[-1]: v.id for v in s.execute(select(EvidenceVersion).where(EvidenceVersion.status == VersionStatus.READY)).scalars()}
    st = ctx.settings
    results = []
    for r in rows:
        plan = (r.get("table_query") or {}).get("plan_raw")
        if not plan:
            continue
        item = spec[r["id"]]
        docs = [item["scope"]] if item["scope"] else item["docs"]
        allowed = [vids[d] for d in docs]
        chunks = [c["chunk_id"] for c in r.get("retrieved") or [] if c.get("chunk_id")]
        row = {"id": r["id"], "category": item["category"], "recorded_status": (r.get("table_query") or {}).get("status")}
        for name, ground in (("off", False), ("on", True)):
            eng = TableEngine(ctx.session_factory, ctx.engine_store if hasattr(ctx, "engine_store") else ctx.store, max_pages=st.parse_max_pages, row_context=True,
                              unit_provenance=st.table_unit_provenance, unit_suffixes=st.table_unit_suffixes) if False else None
            from docket.knowledge.evidence.store import ContentAddressedStore
            eng = TableEngine(ctx.session_factory, ContentAddressedStore(st.evidence_store_path), max_pages=st.parse_max_pages, row_context=True,
                              unit_provenance=st.table_unit_provenance, unit_suffixes=st.table_unit_suffixes)
            tq = TableQuery(eng, Canned(plan), model=st.table_query_model, num_predict=st.table_query_num_predict, max_tables=st.table_query_max_tables,
                            wide_superlatives=True, refuse_unmatched_filters=True, numeric_contract=True,
                            expose_repeats=st.planner_repeated_labels, single_word_heading=st.heading_single_word_grounding,
                            typed_schema=st.planner_typed_schema, source_grounding=ground)
            o = tq.run(item["question"], allowed, chunks, [vids[d] for d in docs])
            rec = o.record or {}
            row[name] = {"status": o.status, "refusal": (rec.get("refusal") or {}).get("code"),
                         "message": (rec.get("refusal") or {}).get("message"), "answer": (o.answer or "")[:200]}
        row["changed"] = row["off"]["status"] != row["on"]["status"] or row["off"]["answer"] != row["on"]["answer"]
        results.append(row)
        print(r["id"], row["off"]["status"], "->", row["on"]["status"], "CHANGED" if row["changed"] else "", flush=True)
    out.write_text(json.dumps(results, indent=1))
    print("plans replayed", len(results), "changed", sum(x["changed"] for x in results))


if __name__ == "__main__":
    main()
