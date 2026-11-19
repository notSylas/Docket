"""E-A2 shared helpers: scratch paths, question sets, document-aware metrics. See ea2_preregistration.md."""
from __future__ import annotations

import math
import os
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ea1_common as E1  # noqa: E402

WORK2 = Path(os.environ.get("EA2_WORK", str(Path.home() / "docket-ea2")))
CORPUS = WORK2 / "corpus" / "lib200"
SUITES = E1.SUITES


class GpuLedger(E1.GpuLedger):
    path = WORK2 / "gpu_ledger.json"


def refuse_unless_scratch() -> None:
    dd = os.environ.get("DOCKET_DATA_DIR", "")
    if not dd or not dd.startswith(str(WORK2)):
        raise SystemExit(f"refusing: DOCKET_DATA_DIR must be inside {WORK2} (got {dd!r})")


def _base(p: str) -> str:
    return Path(p).name.lower()


def primary_questions() -> list[dict]:
    d = yaml.safe_load(open(SUITES / "gold-cuad-scale.yaml"))
    out = []
    for q in d["questions"]:
        if q.get("answerable") and q.get("gold_spans"):
            out.append({
                "id": q["id"], "set": "primary", "type": q["type"], "category": q["id"].split("-")[1],
                "question": q["question"], "gold": [(s, _base(q["source_documents"][0])) for s in q["gold_spans"]],
                "gold_docs": [_base(x) for x in q["source_documents"]],
            })
    return out


def composed_questions(primary: list[dict]) -> list[dict]:
    """Mechanical cross-document composition: two same-category questions over two different contracts."""
    by_cat: dict[str, list[dict]] = {}
    for q in sorted(primary, key=lambda x: x["id"]):
        by_cat.setdefault(q["category"], []).append(q)
    out = []
    for cat, qs in sorted(by_cat.items()):
        for a, b in zip(qs[0::2], qs[1::2]):
            if a["gold_docs"] == b["gold_docs"]:
                continue
            out.append({
                "id": f"x-{cat}-{a['id'].split('-')[-1]}-{b['id'].split('-')[-1]}", "set": "composed", "type": "cross_doc",
                "category": cat, "question": f"{a['question']} Also, for a second contract: {b['question']}",
                "gold": a["gold"] + b["gold"], "gold_docs": a["gold_docs"] + b["gold_docs"],
            })
    return out


def metrics(gold: list[tuple[str, str]], cands: list[dict], pool_n: int | None = None) -> dict:
    """Document-aware retrieval metrics. A chunk is evidence for a span only if it contains the span AND
    its source file is that span's gold document."""
    from docket.eval.scoring import normalize_text

    hay = [normalize_text(c["text"]) for c in cands]
    srcs = [_base(c["src"]) for c in cands]
    ng = [(normalize_text(s), d) for s, d in gold]

    def hit(i, s, d):
        return srcs[i] == d and s in hay[i]

    rel = [sum(1 for s, d in ng if hit(i, s, d)) for i in range(len(cands))]

    def covered(k):
        return [any(hit(i, s, d) for i in range(min(k, len(cands)))) for s, d in ng]

    m: dict = {}
    for k in (5, 10, 12):
        c = covered(k)
        m[f"recall@{k}"] = sum(c) / len(ng)
        m[f"all@{k}"] = all(c)
    first = next((i for i, r in enumerate(rel) if r > 0), None)
    m["mrr"] = 1.0 / (first + 1) if first is not None else 0.0
    dcg = sum(r / math.log2(i + 2) for i, r in enumerate(rel[:10]))
    idcg = sum(r / math.log2(i + 2) for i, r in enumerate(sorted(rel, reverse=True)[:10]))
    m["ndcg@10"] = dcg / idcg if idcg else 0.0
    pool = covered(len(cands))
    m["pool_all"], m["pool_any"] = all(pool), any(pool)
    m["pool_recall"] = sum(pool) / len(ng)
    gold_docs = {d for _, d in ng}
    top12 = srcs[:12]
    m["src_precision@12"] = sum(1 for s in top12 if s in gold_docs) / len(top12) if top12 else 0.0
    m["top1_gold_doc"] = bool(srcs and srcs[0] in gold_docs)
    m["doc_missing_in_pool"] = any(d not in set(srcs) for d in gold_docs)  # document-level miss
    return m
