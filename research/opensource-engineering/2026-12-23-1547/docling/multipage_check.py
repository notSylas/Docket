import os, sys, tempfile, json
os.environ["HF_HUB_OFFLINE"]="1"; os.environ["DOCKET_DATA_DIR"]=tempfile.mkdtemp(); os.environ["OLLAMA_HOST"]="http://127.0.0.1:9"
from pathlib import Path
sys.path.insert(0,"tests/integration")
import importlib.util
spec=importlib.util.spec_from_file_location("t","tests/integration/test_structured_evidence_pdf.py"); t=importlib.util.module_from_spec(spec); spec.loader.exec_module(t)
sys.path.insert(0,"/home/pc/Desktop/Rajdeep_Dev/Docket/research/opensource-engineering/2026-12-23-1547/docling")
import harness as h
root=Path(tempfile.mkdtemp()); docs=root/"src"/"pdf"; docs.mkdir(parents=True); work=root/"w"; work.mkdir()
t._make_pdf(docs, work)
out={}
for native in (False, True):
    lib=h.build_library(root/f"lib{int(native)}", [docs/"register.pdf"], native)
    from docket.services.structure.reader import StructureReader
    from sqlalchemy import select
    from docket.core.db.models import Chunk, EvidenceUnit
    vid=list(lib["versions"].values())[0]
    rec=StructureReader(lib["sessions"],lib["store"]).record(vid,[vid])
    [tb]=rec["tables"]
    cov=[r["coverage"] for r in tb["rows"]]
    with lib["sessions"]() as s:
        chunks=s.execute(select(Chunk)).scalars().all(); units=s.execute(select(EvidenceUnit)).scalars().all()
    print("FRAG", native, [c.text for c in chunks if "PN-1069" in c.text][0][:700].replace("\n","\\n"))
    if native:
        for r in tb["rows"]:
            if r["coverage"]<1: print("LOW", r["coverage"], [c["value"] for c in r["cells"]], r.get("continued"), r["passages"])
        print("TAIL", [c.text[-120:] for c in chunks if "PN-1" in c.text][:6])
    out[native]={"rows":len(tb["rows"]),"min_cov":min(cov),"mean_cov":round(sum(cov)/len(cov),4),"chunks":len(chunks),"units":len(units),
      "pages":sorted({c.page_start for c in chunks if c.page_start}), "split_rows":sum(1 for r in tb["rows"] if r.get("continued")),
      "header_repeated":all(c.text.startswith("| Part number") for c in chunks if "PN-" in c.text and "|" in c.text)}
print(json.dumps(out))
