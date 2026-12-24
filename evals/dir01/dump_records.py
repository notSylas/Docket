import json, sys
sys.path.insert(0, __import__("pathlib").Path(__file__).parent.as_posix())
import common
from docket.core.db.engine import get_session_factory
from docket.knowledge.evidence.store import ContentAddressedStore
from docket.intelligence.tables.engine import TableEngine
from docket.intelligence.query.signals import load_eligible_versions
work = common.setup(sys.argv[1])
ctx = common.context()
eng = TableEngine(get_session_factory(ctx.engine), ContentAddressedStore(ctx.settings.evidence_store_path), max_pages=ctx.settings.parse_max_pages, row_context=True)
vs=[v.version_id for v in load_eligible_versions(ctx.engine)]
recs = eng.records(vs)
for vid, r in recs.items():
    print(vid, r["identity"], r["kind"], [ (t["id"], t.get("sheet"), len(t["rows"]), len(t["columns"])) for t in r["tables"]])
want = sys.argv[2]
for vid, r in recs.items():
    if r["identity"]["file_name"]==want:
        t=r["tables"][int(sys.argv[3])]
        print(json.dumps({k:v for k,v in t.items() if k not in("rows","columns")},default=str)[:1500])
        print("COL", json.dumps(t["columns"][:4],default=str)[:1500])
        print("ROW", json.dumps(t["rows"][:3],default=str)[:2000])
        print("ROW late", json.dumps(t["rows"][len(t["rows"])//2],default=str)[:800])
json.dump(recs, open(sys.argv[4], "w"), default=str)
