"""Routing accuracy on labelled requests, and: does every earlier document question still go to the document engine?"""
import json, pathlib, sys, time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kivon import router

DOCS = ["Board-Memo-Q2-FY2025-26.docx", "Compensation-Policy-Note.docx", "Expenses-FY2025-26.xlsx", "Ops-Review-Q2-FY2025-26.pptx",
        "Revenue-FY2024-25.xlsx", "Revenue-FY2025-26-Budget.xlsx", "Revenue-FY2025-26.xlsx", "Team-Directory-Sep-2025.xlsx",
        "Warehouse-Throughput-Q2.xlsx"]

if __name__ == "__main__":
    rows, previous = [], None
    for line in (ROOT / "bench/routing_cases.jsonl").read_text().splitlines():
        q, want = json.loads(line)
        t = time.perf_counter()
        r = router.route(q, None, DOCS)
        rows.append({"q": q, "want": want, "got": r.name, "by": r.by, "s": round(time.perf_counter() - t, 3)})
    wrong = [r for r in rows if r["want"] != r["got"]]
    leaks = [r for r in wrong if r["want"] in ("documents", "inventory") and r["got"] in ("web", "weather", "hybrid")]
    report = {"cases": len(rows), "correct": len(rows) - len(wrong), "decided_by_model": sum(r["by"] == "model" for r in rows),
              "private_requests_sent_to_network_routes": len(leaks), "wrong": wrong}
    print(json.dumps(report, indent=1))
    (ROOT / f"results/routing_{sys.argv[1] if len(sys.argv) > 1 else 'eval'}.json").write_text(json.dumps(report | {"rows": rows}, indent=1))
