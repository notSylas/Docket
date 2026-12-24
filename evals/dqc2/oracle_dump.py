"""Read-only: tables of a scratch-library document (columns, and rows whose text matches a regex). No model call.
  PY -I oracle_dump.py LIB FILE_SUBSTR [ROW_REGEX]"""
import re, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import devsetup
h = devsetup.setup(sys.argv[1])
ctx, _ = h.make_context(); svc = h.build_services(ctx, ["dqc1"])["dqc1"]
from docket.intelligence.tables.engine import TableEngine
from docket.core.db.engine import get_session_factory
from docket.knowledge.evidence.store import ContentAddressedStore as CAS
from docket.intelligence.query.signals import load_eligible_versions
from docket.intelligence.tables.units import cell_text
arg = sys.argv[3] if len(sys.argv) > 3 else None
finder = arg.startswith("num:") if arg else False
nums = [n.replace(",", "") for n in arg[4:].split(",")] if finder else []
rx = re.compile(arg, re.I) if arg and not finder else None
eng = TableEngine(get_session_factory(svc._engine), CAS(svc._settings.evidence_store_path), row_context=True, unit_provenance=True, unit_suffixes=True)
for v in load_eligible_versions(svc._engine):
    if sys.argv[2] not in v.path.rsplit("/", 1)[-1]:
        continue
    rec = eng.records({v.version_id})[v.version_id]
    for t in rec["tables"]:
        cols = {c["id"]: c["name"] for c in t["columns"]}
        if finder:
            hits = []
            for r in t["rows"]:
                for c in r["cells"]:
                    norm = re.sub(r"[$(),\s†*]", "", cell_text(c)).lstrip("-+")
                    if norm in nums:
                        lab = next((cell_text(x) for x in r["cells"] if x["column_id"] == t["columns"][0]["id"]), "")
                        hits.append(f'      {cols[c["column_id"]][:50]!r} = {cell_text(c)} | row label {lab.strip()[:60]!r} | ctx {r.get("context")} | loc {r.get("locator")}')
            if hits:
                print(f'## {v.path.rsplit("/",1)[-1]} table {t["id"]} sheet={t.get("sheet")} rows={len(t["rows"])} cols={[c["name"][:30] for c in t["columns"][:8]]}')
                print("\n".join(hits[:6]))
            continue
        print(f'## {v.path.rsplit("/",1)[-1]} table {t["id"]} sheet={t.get("sheet")} rows={len(t["rows"])} cols={[ (c["name"][:40]) for c in t["columns"][:14]]}')
        if rx:
            for r in t["rows"]:
                txt = " | ".join(f'{cols[c["column_id"]][:18]}={cell_text(c)[:40]}' for c in r["cells"])
                if rx.search(txt):
                    print("   ", r.get("locator"), r.get("context"), txt[:420])
