"""Write eb2_manifest.json: sha256 of every piece of experiment code, parameters, questions, the scratch library and the preserved dev data,
BEFORE any comparison run. `python eb2_freeze.py` (write) / `python eb2_freeze.py --verify` (re-check; run before reporting)."""
from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import eb2_common as C  # noqa: E402
import eb2_router as R  # noqa: E402

CODE = ["eb2_router.py", "eb2_arms.py", "eb2_lexicon.py", "eb2_collect.py", "eb2_report.py", "eb2_build.py", "eb2_common.py", "eb2_freeze.py",
        "eb2_preregistration.md", "eb2_questions.json", "ea4_manifest.json", "ea4_stats.py", "ea2_collect.py", "ea2_common.py"]


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def build() -> dict:
    sel = json.load(open(C.WORK / "conf_selection.json"))
    qs = json.load(open(C.EXP / "eb2_questions.json"))["questions"]
    tree = hashlib.sha256("".join(f"{k}{v}" for k, v in sorted(sel["library"].items())).encode()).hexdigest()
    return {
        "name": "E-B2 document-aware retrieval experiment: frozen manifest", "frozen_at": time.strftime("%F %T"),
        "label_provenance": "CUAD v1 expert annotations (The Atticus Project, CC BY 4.0) mechanically converted to questions and short verbatim "
                            "spans; NOT reviewed by a Docket human",
        "code_sha256": {f: sha(C.EXP / f) for f in CODE}, "router_params": R.ROUTER_PARAMS,
        "arm_params": {"scoped_top_k": 6, "pool": 30, "final": 12, "scoped_weight": 1.5, "rrf_k": 60, "scope_test": "60 questions x random 60% scope, seed 7"},
        "development_set": {"name": "E-A4 (188 questions, 102 contracts): DEVELOPMENT DATA ONLY, not confirmation", "manifest": "ea4_manifest.json",
                            "index": "copy of ~/docket-ea4/data/kag (ingest 1) at ~/docket-eb2/dev-data"},
        "confirmation_set": {"questions": len(qs), "contracts": len({q["contract"] for q in qs}), "file": "eb2_questions.json",
                             "questions_sha256": sha(C.EXP / "eb2_questions.json"), "library_files": len(sel["library"]), "library_tree_sha256": tree,
                             "targets": len(sel["targets"]), "duplicate_controls": len(sel["dups"]), "family_companies": sel["fam_companies"],
                             "independence": {"targets_excluded_as_earlier_question_targets": sel["targeted_excluded"],
                                              "pool_eligible": sel["pool_eligible"], "target_prior_library_exposure": sel["target_prior_library_exposure"]}},
        "questions": {"by_style": _count(qs, "style"), "by_phrasing": _count(qs, "phrasing"), "by_category": _count(qs, "category")},
    }


def _count(qs, k):
    d: dict = {}
    for q in qs:
        d[q[k]] = d.get(q[k], 0) + 1
    return d


if __name__ == "__main__":
    out = C.EXP / "eb2_manifest.json"
    if "--verify" in sys.argv:
        old = json.load(open(out))
        new = build()
        bad = [f for f in CODE if f not in ("eb2_freeze.py",) and old["code_sha256"][f] != new["code_sha256"][f]]
        print("VERIFY", "OK" if not bad else f"CHANGED: {bad}")
    else:
        json.dump(build(), open(out, "w"), indent=1)
        print("written", out)
