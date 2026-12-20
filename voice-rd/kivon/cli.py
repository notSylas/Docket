"""Typed client for the same gateway the voice runtime uses.   python -m kivon.cli --socket S [question ...]"""
import argparse, json

from .common import CONFIG
from .gateway import upstream


def ask(sock, question, history):
    import http.client
    body = {"question": question, "stream": True, **({"history": history[-6:]} if history else {})}
    s = upstream(sock, "POST", "/v1/ask", json.dumps(body).encode(), "text/event-stream")
    r = http.client.HTTPResponse(s)
    r.begin()
    if r.status != 200:
        return {"answer": f"error {r.status}: {r.read(500).decode(errors='replace')}", "abstained": True, "citations": []}
    event = None
    for line in r:
        line = line.decode().rstrip("\r\n")
        if line.startswith("event: "):
            event = line[7:]
        elif line.startswith("data: ") and event == "result":
            s.close()
            return json.loads(line[6:])
    return {"answer": "the reply ended without a result", "abstained": True, "citations": []}


def show(out):
    print(f"{CONFIG['identity']['name']}{' (no answer)' if out['abstained'] else ''}: {out['answer']}")
    for c in out.get("citations", []):
        print(f"  {c['label']} {c['source_display_name']}\n      {' '.join(c.get('excerpt', '').split())[:200]}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--socket", required=True)
    ap.add_argument("question", nargs="*")
    a = ap.parse_args()
    history = []
    for q in a.question or iter(lambda: input("\nyou> ").strip(), "q"):
        if not q:
            continue
        if a.question:
            print(f"\nyou> {q}")
        out = ask(a.socket, q, history)
        show(out)
        history.append({"question": q, "answer": out["answer"][:20000]})
