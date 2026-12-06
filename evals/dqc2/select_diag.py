"""Reproducible diagnostic-subset selection from the sealed spec, independent of any result or expected performance:
within each category, items are ordered by sha256("dqc2-diag-v1|" + id) and the first n are taken. Only ids, categories and
document names (needed to import them) are printed; no question text or reference is read into the output.
  PY select_diag.py [--write selection_diag.json]"""
import hashlib, json, sys
from pathlib import Path
spec = json.loads((Path(__file__).resolve().parent.parent / "dqc1" / "spec.json").read_text())
N = {"spreadsheet_csv": 6, "pdf_table": 6, "unstructured": 6, "cross_doc": 6, "followup": 3, "mixed": 3}
cats = {}
for q in spec["questions"]:
    if q["answerable"] and q["category"] in N:
        cats.setdefault(q["category"], []).append(q["id"])
chosen = {c: sorted(ids, key=lambda i: hashlib.sha256(f"dqc2-diag-v1|{i}".encode()).hexdigest())[:N[c]] for c, ids in cats.items()}
docs = {q["id"]: q["docs"] for q in spec["questions"]}
out = {"procedure": "per category, first n by sha256('dqc2-diag-v1|'+id)", "spec_content_sha256": spec["content_sha256"], "n": N,
       "available": {c: len(v) for c, v in cats.items()}, "chosen": chosen,
       "consumed_for_development": [i for v in chosen.values() for i in v],
       "documents": sorted({d for v in chosen.values() for i in v for d in docs[i]})}
if "--write" in sys.argv:
    Path(sys.argv[sys.argv.index("--write") + 1]).write_text(json.dumps(out, indent=1))
print(json.dumps({k: out[k] for k in ("available", "chosen")}), len(out["documents"]), "documents")
