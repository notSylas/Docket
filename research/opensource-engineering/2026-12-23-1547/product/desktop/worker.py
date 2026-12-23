"""Scratch worker for the desktop run: tests/fixtures/kernel_worker.py plus the worker's own closed answer_outcome (complete,
partial for January, insufficient_evidence for an abstention). No document is real."""
import json, os, sys, time

STATE = sys.argv[1]
DOCS = [("doc_lease", "Orchard-Lease.pdf"), ("doc_sales", "Kiln-Sales.xlsx")]


def send(obj):
    print(json.dumps(obj), flush=True)


def flag(name):
    return os.path.exists(os.path.join(STATE, name))


def answer(q):
    q = q.lower()
    # The revised report: same name, new version, different figures.
    revised = flag("revised")
    for words, text, name in [(("expenditure", "march"), "Expenditure in March was %s rupees." % ("8,500" if revised else "8,000"), "Kiln-Sales.xlsx"),
                              (("expenditure", "april"), "Expenditure in April was %s rupees." % ("6,000" if revised else "6,500"), "Kiln-Sales.xlsx"),
                              (("january",), "Revenue in January was 15,200 rupees.", "Kiln-Sales.xlsx"),
                              (("february",), "Revenue in February was 14,100 rupees.", "Kiln-Sales.xlsx"),
                              (("dollar",), "The imported clay cost $90.", "Kiln-Sales.xlsx"),
                              (("rent",), "The rent is 42,000 rupees a month, due by the 5th.", "Orchard-Lease.pdf"),
                              (("deposit",), "The deposit is 126,000 rupees.", "Orchard-Lease.pdf")]:
        if all(w in q for w in words):
            doc = "lease" if "Lease" in name else "sales"
            return {"answer": f"{text} [{name}#1]", "abstained": False, "timings": {"total_s": 0.01},
                    "answer_outcome": "partial" if "january" in q else "complete",
                    "citations": [{"label": f"[{name}#1]", "source_display_name": name, "chunk_id": f"c_{doc}", "excerpt": text,
                                   "source_id": "s1", "evidence_version_id": f"v_{doc}2" if revised and doc == "sales" else f"v_{doc}"}]}
    return {"answer": "I don't know based on the available evidence.", "abstained": True, "citations": [], "timings": {"total_s": 0.01},
            "answer_outcome": "insufficient_evidence"}


TEXT = {"doc_lease": "The rent is 42,000 rupees a month. Tenants must give two months of notice. The deposit is 126,000 rupees.",
        "doc_sales": "Month Revenue January 15200 February 14100"}


def stems(text):
    skip = {"the", "what", "how", "is", "are", "do", "does", "of", "in", "our", "my", "a", "an", "to", "and", "i"}
    return {w[:5] for w in "".join(c if c.isalnum() else " " for c in text.lower()).split() if len(w) > 2 and w not in skip}


def analyze(params):
    if params["mode"] == "coverage":
        wanted = stems(params["query"])
        out = []
        for doc_id, name in DOCS:
            titled = stems(name.rsplit(".", 1)[0].replace("-", " "))
            words = titled | stems(TEXT[doc_id])
            out.append({"document_id": doc_id, "name": name, "tabular": name.endswith(".xlsx"), "matched": len(wanted & words),
                        "wanted": len(wanted), "title_matched": len(wanted & titled)})
        return out
    out = []
    for doc_id, name in DOCS:
        if params.get("ids") and doc_id not in params["ids"]:
            continue
        chunk = "c_" + doc_id[4:]
        item = ({"kind": "trend", "text": "Revenue fell from 15200 in January to 14100 in February (-1100, -7.24%).", "chunk_ids": [chunk]}
                if name.endswith(".xlsx") else {"kind": "obligation", "text": TEXT[doc_id].split(". ")[1] + ".", "chunk_ids": [chunk]})
        out.append({"document_id": doc_id, "name": name, "version_id": "v_" + doc_id[4:], "tabular": name.endswith(".xlsx"),
                    "items": [item], "possible": ["how Revenue changes by Month"] if name.endswith(".xlsx") else ["list the obligations"],
                    "citations": [{"label": f"[{name}#1]", "source_display_name": name, "chunk_id": chunk, "excerpt": item["text"],
                                   "source_id": "s1", "evidence_version_id": "v_" + doc_id[4:]}]})
    return out


for line in sys.stdin:
    req = json.loads(line)
    i, method, params = req.get("id"), req.get("method"), req.get("params") or {}
    with open(os.path.join(STATE, "requests.jsonl"), "a") as f:
        f.write(json.dumps({"method": method, "params": params}) + "\n")
    if method == "ping":
        send({"jsonrpc": "2.0", "id": i, "result": {"pong": True, "protocol": 1,
              "features": ["evidence.v1", "documents.v1", "documents.search.v1", "documents.remove.v1", "documents.analyze.v1"]}})
    elif method == "documents.list":
        docs = [{"document_id": d, "name": n, "source_id": "s1", "source_name": "scratch", "status": "ready"} for d, n in DOCS]
        send({"jsonrpc": "2.0", "id": i, "result": {"documents": docs, "total": 2, "library_total": 2}})
    elif method == "documents.analyze":
        if flag("slow_analyze"):
            time.sleep(2.0)
        send({"jsonrpc": "2.0", "id": i, "result": {"documents": analyze(params)}})
    elif method == "documents.remove":
        send({"jsonrpc": "2.0", "id": i, "result": {"outcome": "removed", "name": "Orchard-Lease.pdf", "source_id": "s1",
                                                    "version_ids": ["v_lease"], "original_kept": True}})
    elif method == "evidence.get":
        version = params["allowed_version_ids"][0]
        send({"jsonrpc": "2.0", "id": i, "result": {"outcome": "superseded" if flag("gone_" + version) else "ok"}})
    elif method == "query.ask":
        q = params["question"]
        if "slow" in q.lower():
            time.sleep(2.0)
        if "crash" in q.lower():
            os._exit(3)
        if "explode" in q.lower():
            send({"jsonrpc": "2.0", "id": i, "error": {"code": -32000, "message": "engine failure"}})
        else:
            send({"jsonrpc": "2.0", "id": i, "result": answer(q)})
    else:
        send({"jsonrpc": "2.0", "id": i, "error": {"code": -32601, "message": "method not found"}})
