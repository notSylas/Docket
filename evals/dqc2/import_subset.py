"""Import only the documents the 30 development controls use into a scratch library (no real library; no question content read).
  PY -I import_subset.py WORK CORPUS"""
import json, shutil, sys, hashlib, time
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
from pathlib import Path
DQC1 = Path(__file__).resolve().parent.parent / "dqc1"
sys.path.insert(0, str(DQC1))
import devsetup; harness = devsetup.setup(sys.argv[1])


def main():
    work, corpus = Path(sys.argv[1]).resolve(), Path(sys.argv[2])

    spec = json.loads((DQC1 / "spec.json").read_text())
    ctl = {q["id"]: q for q in spec["questions"] if q["category"] in ("authorization", "unanswerable", "conflict", "ambiguity")}
    names = sorted(spec["documents"]) if "--all" in sys.argv else sorted({d for q in ctl.values() for d in [*q["docs"], *q.get("forbidden_docs", [])]})
    (work / "docs").mkdir(parents=True, exist_ok=True)
    for n in names:
        shutil.copy2(corpus / "documents" / n, work / "docs" / n)
        assert hashlib.sha256((work / "docs" / n).read_bytes()).hexdigest() == spec["documents"][n]["sha256"], n
    ctx, _ = harness.make_context()
    src = ctx.source_manager.register_source(work / "docs")
    t = time.time()
    r = ctx.pipeline.run_ingestion_for_source(src.id)
    print("import", r.status, r.files_processed, r.files_failed, len(names), round(time.time() - t), flush=True)


if __name__ == "__main__":
    main()
