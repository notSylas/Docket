"""DQC-2 development replay (zero model calls): the planner outputs RECORDED in DQC-1 run1 are fed to the table path with the
DQC-2 behaviours off and on, over a scratch library WORK (never a real one). Development data only: the 30 executed controls.
  PY -I replay.py WORK OUT.json [--ids c04,g03] [--recorded RAW.jsonl]
"""
import json, sys, argparse
from pathlib import Path

HERE = Path(__file__).resolve().parent
DQC1 = HERE.parent / "dqc1"


class Canned:
    def __init__(self, raw):
        self.raw = raw

    def generate(self, **kw):
        return self.raw


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("work"); ap.add_argument("out"); ap.add_argument("--ids", default="")
    ap.add_argument("--recorded", default=str(DQC1 / "results" / "run1" / "raw.jsonl"))
    a = ap.parse_args()
    sys.path.insert(0, str(HERE))
    import devsetup
    harness = devsetup.setup(a.work)
    spec = {q["id"]: q for q in json.loads((DQC1 / "spec.json").read_text())["questions"]}
    rows = [json.loads(l) for l in open(a.recorded) if l.strip()]
    ids = set(a.ids.split(",")) if a.ids else None
    ctx, _ = harness.make_context()
    from docket.core.db.models import EvidenceVersion, VersionStatus
    from docket.knowledge.evidence.store import ContentAddressedStore
    from docket.intelligence.tables.engine import TableEngine
    from docket.intelligence.tables.query import TableQuery
    from sqlalchemy import select
    with ctx.session_factory() as s:
        vids = {v.file_path.rsplit("/", 1)[-1]: v.id for v in s.execute(select(EvidenceVersion).where(EvidenceVersion.status == VersionStatus.READY)).scalars()}
    st = ctx.settings
    out = []
    for r in rows:
        if ids and r["id"] not in ids:
            continue
        plan = (r.get("table_query") or {}).get("plan_raw")
        if not plan:
            continue
        item = spec[r["id"]]
        docs = [item["scope"]] if item["scope"] else item["docs"]
        allowed = [vids[d] for d in docs]
        chunks = [c["chunk_id"] for c in r.get("retrieved") or [] if c.get("chunk_id")]
        row = {"id": r["id"], "category": item["category"]}
        for name, alt in (("off", False), ("on", True)):
            eng = TableEngine(ctx.session_factory, ContentAddressedStore(st.evidence_store_path), max_pages=st.parse_max_pages, row_context=True,
                              unit_provenance=st.table_unit_provenance, unit_suffixes=st.table_unit_suffixes)
            tq = TableQuery(eng, Canned(plan), model=st.table_query_model, num_predict=st.table_query_num_predict, max_tables=st.table_query_max_tables,
                            wide_superlatives=True, refuse_unmatched_filters=True, numeric_contract=True,
                            expose_repeats=st.planner_repeated_labels, single_word_heading=st.heading_single_word_grounding,
                            typed_schema=st.planner_typed_schema, source_grounding=st.planner_source_grounding, alternatives=alt)
            o = tq.run(item["question"], allowed, chunks, [vids[d] for d in docs])
            rec = o.record or {}
            row[name] = {"status": o.status, "outcome": rec.get("outcome"), "refusal": (rec.get("refusal") or {}).get("code"),
                         "message": (rec.get("refusal") or {}).get("message"), "answer": (o.answer or "")[:1500]}
        out.append(row)
        print(r["id"], row["off"]["status"], "->", row["on"]["status"], row["on"]["outcome"] or "", flush=True)
    Path(a.out).write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
