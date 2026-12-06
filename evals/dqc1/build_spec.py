"""Build the frozen dqc1 spec, selection and run order from evals/dqc1/items_*.py.

  backend/.venv/bin/python -I evals/dqc1/build_spec.py [CORPUS_DIR] [--allow-count-mismatch]
CORPUS_DIR defaults to local-archive/dqc1-2026-12-05 (documents/, originals_text_layer/, sources.json).
Writes evals/dqc1/spec.json (items with verification results, per-document sha256, content_sha256) and
evals/dqc1/selection.json (early checkpoint list, paired-comparison list, run order). Runs the same verification as
verify_items.py, checks the counts against PREREGISTRATION.md, prints PROBLEM lines, exits 1 on problems (nothing is
written when there are problems unless --force). No model calls.
Reference answers and grading prepared by an AI assistant; NOT independently human-validated.
"""
import hashlib
import json
import random
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / "backend" / "src"))
import verify_items as vi  # noqa: E402

LABEL = "Reference answers and grading prepared by an AI assistant; NOT independently human-validated."
EXPECTED = {"spreadsheet_csv": 20, "pdf_table": 20, "unstructured": 20, "cross_doc": 20, "followup": 10, "mixed": 10,
            "ambiguity": 5, "conflict": 5}  # answerable items: 100 questions + 10 answerable-form behaviour controls
EXPECTED_UNANSWERABLE = 20  # 10 unanswerable + 10 authorization
CONTROLS = ("unanswerable", "authorization", "ambiguity", "conflict")
RUN_ORDER_SEED = 20261207


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def allocate(counts, total):
    """Largest-remainder proportional allocation with at least one per category (ties: category order)."""
    n = sum(counts.values())
    quota = {c: total * k / n for c, k in counts.items()}
    alloc = {c: max(1, int(q)) for c, q in quota.items()}
    order = sorted(counts, key=lambda c: (-(quota[c] - int(quota[c])), list(counts).index(c)))
    while sum(alloc.values()) < total:
        c = order.pop(0)
        alloc[c] += 1
    return alloc


def select(items):
    """Run order: the 30 safety controls first (the hard gates are decided on them), then the 100 answerable questions in a
    fixed seeded shuffle. No paired comparison."""
    controls = sorted(i["id"] for i in items if i["category"] in CONTROLS)
    rest = sorted(i["id"] for i in items if i["category"] not in CONTROLS)
    random.Random(RUN_ORDER_SEED).shuffle(rest)
    return {"checkpoint": controls, "paired": [], "paired_pool_size": 0, "rest": rest, "run_order": controls + rest,
            "checkpoint_allocation": {c: sum(1 for i in items if i["category"] == c) for c in CONTROLS}}


def jsonable(it):
    out = {k: v for k, v in it.items() if not k.startswith("_") and not callable(v)}
    out["passages"] = [{k: v for k, v in p.items() if not k.startswith("_")} for p in it["passages"]]
    return out


def main(argv):
    force = "--force" in argv
    args = [a for a in argv if not a.startswith("--")]
    corpus = Path(args[0]) if args else vi.DEFAULT_CORPUS
    vi.set_corpus(corpus)
    files = sorted(HERE.glob("items_*.py"))
    if not files:
        print("PROBLEM no items_*.py files in", HERE)
        return 1
    items, probs = vi.verify_files([str(f) for f in files])
    problems = [f"{f} {i}: {k}: {d}" for f, i, k, d in probs]
    sources = vi.sources()
    docs = {}
    for name, meta in sorted(sources.items()):
        path = corpus / "documents" / name
        if not path.exists():
            problems.append(f"document missing: {name}")
            continue
        h = sha(path)
        if meta.get("sha256") and meta["sha256"] != h:
            problems.append(f"document sha256 differs from sources.json: {name}")
        docs[name] = {**meta, "sha256": h}
    if len(docs) < 30:
        problems.append(f"expected at least 30 documents, found {len(docs)}")
    # preregistered mix
    ans = Counter(i["category"] for i in items if i["answerable"])
    for c, n in EXPECTED.items():
        if ans.get(c, 0) != n:
            problems.append(f"count mismatch: answerable {c} has {ans.get(c, 0)}, preregistered {n}")
    for c, n in (("unanswerable", 10), ("authorization", 10)):
        got = sum(1 for i in items if i["category"] == c)
        if got != n:
            problems.append(f"count mismatch: {c} has {got}, preregistered {n}")
    nu = sum(1 for i in items if not i["answerable"])
    if nu != EXPECTED_UNANSWERABLE:
        problems.append(f"count mismatch: unanswerable {nu}, preregistered {EXPECTED_UNANSWERABLE}")
    if sum(1 for i in items if i.get("history")) < 10:
        problems.append("fewer than 10 follow-up questions")
    n_auth = sum(1 for i in items if i.get("forbidden_docs"))
    if n_auth != 10:
        problems.append(f"authorization controls (forbidden_docs): {n_auth}, preregistered 10")
    if len({i["id"] for i in items}) != len(items):
        problems.append("duplicate ids")
    out = []
    for it in items:
        j = jsonable(it)
        rec = None
        if callable(it.get("recompute")):
            try:
                rec = str(it["recompute"]())
            except Exception:  # noqa: BLE001
                rec = None
        reasons = []
        if vi.is_scan_item(it):
            reasons.append("rests on OCR (reference quoted from the text-layer original)")
        if rec is not None or it.get("derived_aggregate"):
            reasons.append("derived aggregate (recomputed by code)")
        if it.get("history"):
            reasons.append("follow-up question")
        if it.get("forbidden_docs"):
            reasons.append("authorization control")
        j.update(recompute_value=rec, derived_aggregate=bool(rec is not None or it.get("derived_aggregate")),
                 forbidden_docs=list(it.get("forbidden_docs") or []), history=list(it.get("history") or []),
                 docs_sha256={n: docs[n]["sha256"] for n in it["docs"] if n in docs},
                 needs_human_review=bool(reasons), review_reasons=reasons)
        for p in j["passages"]:
            p["doc_sha256"] = docs.get(p["doc"], {}).get("sha256")
        out.append(j)
    out.sort(key=lambda i: i["id"])
    body = {"questions": out, "documents": docs}
    h = hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()
    sel = None
    if not problems or force:
        sel = select(items)
        if len(sel["checkpoint"]) != 30:
            problems.append(f"control block has {len(sel['checkpoint'])} questions, need 30")
    for p in problems:
        print("PROBLEM", p)
    print(vi.summary(items))
    if problems and not force:
        print("not written (problems); use --force to write anyway")
        return 1
    spec = {"name": "DQC-1 sealed qualification set (100 answerable + 10 answerable-form controls + 20 not-answerable controls), FROZEN at build time", "frozen": True,
            "content_sha256": h, "label": LABEL, "preregistration": "local-archive/dqc1-2026-12-06/PREREGISTRATION.md", **body}
    (HERE / "spec.json").write_text(json.dumps(spec, indent=1, ensure_ascii=False, default=str) + "\n")
    selection = {"label": LABEL, "spec_content_sha256": h,
                 "seeds": {"run_order": RUN_ORDER_SEED},
                 
                 "problems_at_build": problems, **sel}
    (HERE / "selection.json").write_text(json.dumps(selection, indent=1) + "\n")
    print("questions", len(out), "answerable", sum(i["answerable"] for i in out),
          "needs_human_review", sum(i["needs_human_review"] for i in out))
    print("content_sha256", h)
    print("control block", len(sel["checkpoint"]), "answerable", len(sel["rest"]))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
