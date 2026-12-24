"""Remove a document through a RUNNING scratch release candidate (the gateway socket the desktop uses) and look for it
afterwards everywhere it could be: listing, a repeated question, the restored conversation, reopened citations, and every
byte under the data directory. Uses up to two model generations.

  python tools/removal_e2e.py DATA_DIR WORK_DIR          import, ask, remove, verify
  python tools/removal_e2e.py DATA_DIR WORK_DIR recheck  after a restart: verify again (no model)
"""
import json, pathlib, sys, time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from kivon.cli import ask
from kivon.gateway import upstream_call

SECRET = ("7,391", "7391")
QUESTION = "What is the Zebrafinch retention bonus?"


def call(sock, path, body=None):
    status, data = upstream_call(sock, "POST" if body is not None else "GET", path, json.dumps(body).encode() if body is not None else b"")
    assert status in (200, 202), (path, status, data[:200])
    return json.loads(data)


def holding(data: pathlib.Path, words) -> list[str]:
    hits = []
    for p in data.rglob("*"):
        if p.is_file() and not p.is_symlink():
            blob = p.read_bytes()
            hits += [f"{p.relative_to(data)}:{w}" for w in words if w.encode() in blob]
    return hits


def names(sock):
    return sorted(d["name"] for d in call(sock, "/v1/documents?limit=500")["documents"])


def check(label, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'}  {label} {detail}")
    return ok


def verify(sock, data, original, evidence) -> bool:
    ok = check("not listed", "zebrafinch-bonus.txt" not in names(sock), str(names(sock)))
    ok &= check("other documents still listed", len(names(sock)) >= 4)
    turns = call(sock, "/v1/kivon/conversations")["turns"]
    text = json.dumps(turns)
    ok &= check("restored conversation holds no figure", not any(w in text for w in SECRET))
    if evidence:
        status, reply = upstream_call(sock, "POST", "/v1/evidence/get", json.dumps(evidence).encode())
        ok &= check("earlier citation cannot be reopened", not any(w in reply.decode() for w in SECRET), f"HTTP {status} {reply[:80]!r}")
    hits = holding(data, SECRET)
    ok &= check("no byte of the figure under the data directory", not hits, str(hits))
    ok &= check("the original file is untouched", original.read_text().startswith("The Zebrafinch"))
    return bool(ok)


def main():
    data, work = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
    sock = data / ".alpha" / "k.sock"
    original = work / "zebrafinch-bonus.txt"
    saved = work / "evidence.json"
    if sys.argv[3:] == ["recheck"]:
        sys.exit(0 if verify(sock, data, original, json.loads(saved.read_text())) else 1)
    original.write_text("The Zebrafinch retention bonus is 7,391 rupees, payable in June to staff who stay a year.\n")
    job = call(sock, "/v1/imports", {"paths": [str(original)]})["import_id"]
    while call(sock, f"/v1/imports/{job}")["state"] not in ("succeeded", "partial", "failed", "cancelled"):
        time.sleep(0.3)
    call(sock, "/v1/kivon/conversations", {"action": "new"})
    # Through /v1/tasks (the desktop's path) so there is a citation grant that could be reopened afterwards.
    task = call(sock, "/v1/tasks", {"kind": "ask", "question": QUESTION})["task_id"]
    stream = upstream_call(sock, "GET", f"/v1/tasks/{task}/events")[1].decode()
    result = next(json.loads(l[6:])["result"] for l in stream.splitlines() if l.startswith("data: ") and '"result"' in l and '"answer"' in l)
    cite = (result.get("citations") or [{}])[0]
    check("answered from the document before removal", any(w in result["answer"] for w in SECRET), repr(result["answer"][:120]))
    evidence = {"task_id": task, "chunk_id": cite.get("chunk_id", "")}
    saved.write_text(json.dumps(evidence))
    print("      reopen before removal:", upstream_call(sock, "POST", "/v1/evidence/get", json.dumps(evidence).encode())[1][:90])
    doc = next(d for d in call(sock, "/v1/documents?limit=500")["documents"] if d["name"] == original.name)
    t = time.time()
    status, reply = upstream_call(sock, "POST", "/v1/documents/remove", json.dumps({"document_id": doc["document_id"]}).encode())
    check("removal accepted", status == 200, f"{time.time() - t:.2f}s {reply.decode()}")
    ok = verify(sock, data, original, evidence)
    again = ask(sock, QUESTION, [{"question": QUESTION, "answer": result["answer"]}])
    ok &= check("asking again does not recover it", not any(w in again["answer"] for w in SECRET), repr(again["answer"][:160]))
    status, reply = upstream_call(sock, "POST", "/v1/documents/remove", json.dumps({"document_id": doc["document_id"]}).encode())
    ok &= check("removing it twice is refused", status == 404, str(status))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
