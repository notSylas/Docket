"""E-A3 shared setup: independent CUAD library path constants. Reuses the E-A2 document-aware metric code
by re-pointing its scratch paths (no copy of the metric logic). See ea3_preregistration.md."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ea2_common as C2  # noqa: E402

WORK3 = Path.home() / "docket-ea3"
CORPUS3 = WORK3 / "corpus" / "lib200b"
RAW = WORK3 / "raw" / "CUAD_v1"
MANIFEST = Path(__file__).resolve().parent / "ea3_manifest.json"

# Re-point the E-A2 helpers (paths, GPU ledger, scratch guard) at the E-A3 scratch tree.
C2.WORK2 = WORK3
C2.CORPUS = CORPUS3
C2.GpuLedger.path = WORK3 / "gpu_ledger.json"

metrics = C2.metrics
E1 = C2.E1
GpuLedger = C2.GpuLedger


def questions() -> list[dict]:
    import json

    m = json.load(open(MANIFEST))
    out = []
    for q in m["questions"]:
        out.append({"id": q["id"], "set": "confirm", "type": q["type"], "category": q["category"], "style": q["style"],
                    "phrasing": q["phrasing"], "question": q["question"],
                    "gold": [(s, d.lower()) for s, d in q["gold"]], "gold_docs": [d.lower() for d in q["gold_docs"]],
                    "same_company_docs": q["same_company_docs"]})
    return out
