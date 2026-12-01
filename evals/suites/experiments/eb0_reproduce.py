"""E-B0 reproduction (consolidated from the diagnostic scripts): classify the 59 chunk-level misses of E-A4.

  PYTHONPATH=<repo>/backend/src python eb0_reproduce.py [--ea4 ~/docket-ea4]
Read-only: opens the preserved E-A4 KAG index with mode=ro&immutable=1 and reads collect.json + ea4_per_question.csv.
Expected: 59 = R 11 + P1 32 + P2 7 + P3 6 + P4 3 (see docs/research/upgrade/26-eb0-retrieval-failure-root-cause.md)."""
from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

CATMAP = {"Anti-Assignment": "anti_assignment", "Audit Rights": "audit_rights", "Exclusivity": "exclusivity", "Governing Law": "governing_law",
          "Insurance": "insurance", "Non-Compete": "non_compete", "Renewal Term": "renewal", "Termination For Convenience": "termination_for_convenience",
          "Expiration Date": "expiration", "Agreement Date": "effective_date"}


def classify(ea4: Path) -> list[dict]:
    from docket.eval.scoring import normalize_text
    from docket.services.documents import kag

    col = json.load(open(ea4 / "out" / "collect.json"))
    rows = {r["id"]: r for r in csv.DictReader(open(HERE / "ea4_run_artifacts" / "ea4_per_question.csv"))}
    con = sqlite3.connect(f"file:{ea4}/data/kag/docket.sqlite3?mode=ro&immutable=1", uri=True)
    docs = {(fn or "").lower(): ev for fn, ev in con.execute("select file_name, evidence_version_id from documents")}
    chunks: dict[str, list] = {}
    for cid, ev, o, t in con.execute("select id, evidence_version_id, ordinal, text from chunks order by evidence_version_id, ordinal"):
        chunks.setdefault(ev, []).append((cid, normalize_text(t)))
    tags: dict[str, set] = {}
    for ct, cid in con.execute("select clause_type, chunk_id from kag_document_clauses"):
        tags.setdefault(cid, set()).add(ct)
    out = []
    for q in col["questions"]:
        r = rows[q["id"]]
        if not (r["A30_all12"] == "0" and r["pool30_all_spans"] == "0" and r["gold_doc_missing_in_pool"] == "0"):
            continue
        k = q["arms"]["kag:K30"]
        gd = q["gold_docs"][0].lower()
        oc = CATMAP[q["category"]]
        gn = normalize_text(q["gold"][0][0])
        gids = [cid for cid, t in chunks[docs[gd]] if gn in t]
        det = kag.detect_clause_type(q["question"])
        plan_docs = {Path(x).name.lower() for x in k["plan_docs"] if x}
        active = bool(k["plan_active"])
        K = r["K30_all12"] == "1"
        tagged = any(oc in tags.get(g, ()) for g in gids)
        if K:
            p = "R"
        elif not active:
            p = "P1"
        elif gd not in plan_docs:
            p = "P2"
        elif not (det and det.name == oc):
            p = "P3"
        elif not tagged:
            p = "P4"
        else:
            p = "P5"
        out.append({"id": q["id"], "primary": p, "style": q["style"], "phrasing": q["phrasing"], "format": q["format"], "category": q["category"]})
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ea4", default=str(Path.home() / "docket-ea4"))
    a = ap.parse_args()
    res = classify(Path(a.ea4))
    print(len(res), dict(sorted(Counter(r["primary"] for r in res).items())))


if __name__ == "__main__":
    main()
