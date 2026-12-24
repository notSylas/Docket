"""Classify why the planner returned 'none' for g01: print what the planner is shown (no generative call)."""
import json, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import devsetup
h = devsetup.setup("/tmp/dqc2work")
spec = {q["id"]: q for q in json.loads((HERE.parent / "dqc1" / "spec.json").read_text())["questions"]}
ctx, _ = h.make_context()
from docket.core.db.models import EvidenceVersion
from docket.knowledge.evidence.store import ContentAddressedStore
from docket.intelligence.tables.engine import TableEngine
from docket.intelligence.tables.query import TableQuery, describe
from sqlalchemy import select
q = spec[sys.argv[1]]
with ctx.session_factory() as s:
    vid = [v.id for v in s.execute(select(EvidenceVersion)).scalars() if v.file_path.endswith(q["docs"][0])][0]
st = ctx.settings
eng = TableEngine(ctx.session_factory, ContentAddressedStore(st.evidence_store_path), max_pages=st.parse_max_pages, row_context=True, unit_provenance=True)
recs = eng.records([vid])
tq = TableQuery(eng, None, expose_repeats=True, typed_schema=True, alternatives=True)
cand = tq.candidates(recs, [], [vid], q["question"], {vid})
print("question:", q["question"], "| tables offered:", len(cand))
for n, (v, rec, tab) in enumerate(cand, 1):
    t = describe(f"T{n}", rec, tab, q["question"], expose_repeats=True, matching_labels=True)
    print(f"--- T{n}: {len(tab['columns'])} columns, {len(tab['rows'])} rows, chars {len(t)}")
    print(t[:600]); print("\n".join(l for l in t.splitlines() if "sharing a word" in l))
from docket.intelligence.tables.query import _matching_labels
from docket.intelligence.tables.units import is_label_column
tab = cand[0][2]
print("label cols:", [c["name"] for c in tab["columns"] if is_label_column(c)])
print("matching:", _matching_labels(tab, q["question"]))
print([ (r["locator"], [c["value"] for c in r["cells"][:3]]) for r in tab["rows"] if "ospital" in str([c["value"] for c in r["cells"][:3]])][:4])
