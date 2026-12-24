"""Print the tables of documents whose file name contains a word: id, shape, headings, first labels (library read only)."""
import sys
sys.path.insert(0, "evals/dqc2")
import devsetup
h = devsetup.setup(sys.argv[1])
ctx, _ = h.make_context(); svc = h.build_services(ctx, ["dqc1"])["dqc1"]
from docket.intelligence.tables.engine import TableEngine
from docket.core.db.engine import get_session_factory
from docket.knowledge.evidence.store import ContentAddressedStore as CAS
from docket.intelligence.query.signals import load_eligible_versions
from docket.intelligence.tables.units import cell_text
vers = {v.version_id: v for v in load_eligible_versions(svc._engine)}
eng = TableEngine(get_session_factory(svc._engine), CAS(svc._settings.evidence_store_path), row_context=True, unit_provenance=True, unit_suffixes=True)
for word in sys.argv[2:]:
    for vid, v in vers.items():
        if word in v.path.rsplit("/", 1)[-1]:
            rec = eng.records({vid})[vid]
            for t in rec["tables"]:
                cols = [c["name"] for c in t["columns"]]
                lab = t["columns"][0]
                firsts = [cell_text(next((c for c in r["cells"] if c["column_id"] == lab["id"]), None)).strip()[:30] for r in t["rows"][:3]]
                print(word, t["id"], len(t["rows"]), "|", cols[:9], "|", firsts, "|", [x[:60] for x in eng.table_context(vid, t, {vid})[:1]])
