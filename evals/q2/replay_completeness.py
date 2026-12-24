"""Q2 offline completeness replay (ZERO model calls): the recorded answer text plus the recorded prompt evidence of one trace go
back through `query.completeness.check_completeness`, over a SCRATCH COPY of that run's library (chunk text only, read-only).
  PY -I replay_completeness.py LIB_COPY RAW_DIR IDS [--src SRC]
Prints, per case, the recorded completeness status and the replayed one with the unmet obligation sentences.
"""
import argparse, json, re, sqlite3, sys
from pathlib import Path
from types import SimpleNamespace as NS

REPO = Path(__file__).resolve().parents[2]
ap = argparse.ArgumentParser()
ap.add_argument("lib"); ap.add_argument("raw"); ap.add_argument("ids")
ap.add_argument("--src", default=str(REPO / "services" / "document-worker" / "src"))
a = ap.parse_args()
sys.path.insert(0, a.src)
from docket.services.query import completeness as cp

db = sqlite3.connect(f"file:{Path(a.lib).resolve()}/docket.sqlite3?mode=ro", uri=True)


def chunk(cid, label):
    r = db.execute("select c.id,c.evidence_version_id,c.text,s.display_name from chunks c join sources s on s.id=c.source_id where c.id=?", (cid,)).fetchone()
    return NS(chunk_id=r[0], evidence_version_id=r[1], text=r[2], source_display_name=r[3] or "", citation_label=label)


for cid in a.ids.split(","):
    d = json.loads((Path(a.raw) / f"{cid}.json").read_text())
    resp = d["out"]["response"]
    t = resp["diagnostic_trace"]
    answer = resp["answer"]
    resolved = []
    for ev in t["evidence_selected"]:
        c = chunk(ev["chunk_id"], f"[{ev['document']} #{ev['chunk_id'][:12]}]")
        resolved.append(c)
    versions = list((t.get("authorized_scope") or {}).get("version_ids") or [])
    groups = [(v,) for v in versions]
    # label of each chunk as the answer cites it
    labels = {re.sub(r"\s", "", c["label"]): c for c in resp.get("citations") or []}
    for c in resolved:
        for cit in resp.get("citations") or []:
            if cit["chunk_id"] == c.chunk_id:
                c.citation_label = cit["label"]
    rep = cp.check_completeness(d["out"]["question"], answer, resolved, groups)
    print(cid, "recorded:", (t.get("decision") or {}).get("completeness"), "replayed:", rep and rep.status)
    if rep:
        for doc in rep.documents:
            print("  ", doc.name, doc.status, [s[:140] for s in (doc.missing or [])][:4])
