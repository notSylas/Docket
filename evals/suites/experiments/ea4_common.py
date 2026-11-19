"""E-A4 shared setup (paths, manifest loader). Re-points the E-A2 document-aware metric helpers at ~/docket-ea4.
Import this module LAST if another ea*_common is also imported (the last import wins the path patch)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ea2_common as C2  # noqa: E402

WORK4 = Path.home() / "docket-ea4"
CORPUS4 = WORK4 / "corpus" / "lib300"
RAW = Path.home() / "docket-ea3" / "raw" / "CUAD_v1"          # CUAD csv + txt (extracted in E-A3, read-only here)
RAW_PDF = WORK4 / "raw" / "pdf"
ZIP = Path.home() / "docket-scale" / "cuad_zip" / "CUAD_v1.zip"
MANIFEST = Path(__file__).resolve().parent / "ea4_manifest.json"

C2.WORK2 = WORK4
C2.CORPUS = CORPUS4
C2.GpuLedger.path = WORK4 / "gpu_ledger.json"

metrics = C2.metrics
E1 = C2.E1
GpuLedger = C2.GpuLedger


def questions() -> list[dict]:
    import json

    m = json.load(open(MANIFEST))
    out = []
    for q in m["questions"]:
        d = dict(q)
        d["gold"] = [(s, doc.lower()) for s, doc in q["gold"]]
        d["gold_docs"] = [x.lower() for x in q["gold_docs"]]
        d["same_company_docs"] = [x.lower() for x in q.get("same_company_docs", [])]
        d["set"] = "confirm"
        out.append(d)
    return out
