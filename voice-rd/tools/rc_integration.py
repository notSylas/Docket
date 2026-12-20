"""Integrated exercise of a RUNNING scratch release candidate, through the same gateway socket the desktop and voice use.

  python tools/rc_integration.py STATE_DIR typed            a typed conversation (USES model generations)
  python tools/rc_integration.py STATE_DIR ask "q" ...      individual questions in the current conversation
  python tools/rc_integration.py STATE_DIR convs            conversation commands and restoration (no model)
  python tools/rc_integration.py STATE_DIR show             the current conversation as a client would restore it (no model)
Appends every exchange with its wall time to STATE_DIR/integration.jsonl.
"""
import json, pathlib, sys, time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from kivon.cli import ask
from kivon.gateway import upstream_json

TYPED = [
    "What documents do I have?",
    "How much revenue did we make in March?",
    "And April?",
    "What is the difference between these two months?",
    "What's the percentage change between them?",
    "What else do you think would be useful to analyze?",
    "Actually, let's look at expenses instead.",
    "What is the notice period in the supplier agreement?",
    "Are there any exceptions?",
    "What does the staff handbook say about annual leave?",
    "What is the price of a masala chai?",
    "What was the revenue in December?",
    "Good morning, how are you?",
    "What is 18 percent of 45000?",
]


def conversations(sock, **body):
    return upstream_json(sock, "POST", "/v1/kivon/conversations", json.dumps(body).encode())


def main():
    state, what, rest = pathlib.Path(sys.argv[1]), sys.argv[2], sys.argv[3:]
    sock = state / "k.sock"
    log = (state / "integration.jsonl").open("a")

    def turn(q, history):
        t = time.time()
        out = ask(sock, q, history)
        wall = round(time.time() - t, 2)
        history.append({"question": q, "answer": out["answer"][:4000]})
        cites = sorted({c["source_display_name"] for c in out.get("citations", [])})
        print(f"\n> {q}\n  [{wall}s{' ABSTAINED' if out.get('abstained') else ''}] {out['answer'][:700]}\n  cites: {cites}", flush=True)
        log.write(json.dumps({"q": q, "wall_s": wall, "abstained": out.get("abstained"), "answer": out["answer"], "cites": cites}) + "\n")

    if what in ("typed", "ask"):
        history = [{"question": t["question"], "answer": t["answer"]} for t in conversations(sock, action="list").get("turns", [])][-6:]
        for q in rest or TYPED:
            turn(q, history)
    elif what == "show":
        s = conversations(sock, action="list")
        for t in s["turns"]:
            print(f"> {t['question']}\n  {t['answer'][:160]!r} withheld={t.get('withheld', False)} cites={len(t.get('citations', []))} spoken={t.get('spoken')}")
    elif what == "convs":
        first = conversations(sock, action="list")
        new = conversations(sock, action="new")
        assert new["current"] != first["current"] and new["turns"] == [], "a new conversation starts empty"
        conversations(sock, action="rename", id=new["current"], title="Scratch check")
        turn("What is 987 times 3?", [])
        hits = conversations(sock, action="search", query="987 times")["conversations"]
        assert [h["title"] for h in hits] == ["Scratch check"], hits
        back = conversations(sock, action="switch", id=first["current"])
        assert len(back["turns"]) == len(first["turns"]) and all("987 times" not in t["question"] for t in back["turns"]), "no leakage"
        gone = conversations(sock, action="delete", id=new["current"])
        assert new["current"] not in [c["id"] for c in gone["conversations"]] and gone["current"] == first["current"]
        try:
            conversations(sock, action="switch", id=new["current"])
            raise AssertionError("a deleted conversation was reopened")
        except RuntimeError as e:
            assert "no such conversation" in str(e)
        print("conversations: new, rename, search, switch without leakage, delete and reject-deleted all behaved")


if __name__ == "__main__":
    main()
