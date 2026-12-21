"""Local conversation storage: one small JSON file per conversation, owned by the gateway because every typed and spoken turn
passes through it. A turn keeps what the user asked, the question actually sent, the answer shown, whether it abstained and
REFERENCES to its evidence (document, version, chunk). It never keeps microphone audio, hidden reasoning or the evidence text
itself: reopening a citation goes back to the daemon, which applies its own authorization. The working state saved with a
conversation holds column names and row keys only, never figures.
"""
from __future__ import annotations
import json
import threading
import time, os, pathlib, re, time, uuid

MAX_TURNS = 300
REMOVED = "You removed the document this answer came from, so the answer has been deleted."
_ID = re.compile(r"^c[0-9a-f]{12}$")


def _now() -> float:
    return round(time.time(), 3)


def refs(citations: list[dict] | None) -> list[dict]:
    keep = ("source_display_name", "source_id", "evidence_version_id", "chunk_id", "label")
    return [{k: c[k] for k in keep if k in c} for c in citations or []]


def _locked(fn):
    def run(self, *a, **k):
        with self.lock:
            return fn(self, *a, **k)
    run.__name__ = fn.__name__
    return run


class Store:
    def __init__(self, root: str | os.PathLike):
        self.root = pathlib.Path(root)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.current: str | None = None
        self.lock = threading.RLock()                 # read-modify-write of one file is never interleaved within this process

    def _path(self, cid: str) -> pathlib.Path:
        if not _ID.match(cid or ""):
            raise KeyError("no such conversation")
        return self.root / f"{cid}.json"

    def _read(self, cid: str) -> dict:
        p = self._path(cid)
        try:
            c = json.loads(p.read_text())
            assert isinstance(c, dict) and c.get("id") == cid and isinstance(c.get("turns"), list)
            return c
        except FileNotFoundError:
            raise KeyError("no such conversation") from None
        except (OSError, ValueError, AssertionError):
            # A damaged file is set aside (kept for inspection) instead of being served or silently overwritten.
            try:
                os.replace(p, p.with_suffix(f".corrupt-{int(time.time())}"))
            except OSError:
                pass
            raise KeyError("no such conversation") from None

    def _write(self, conv: dict) -> None:
        p = self._path(conv["id"])
        tmp = p.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")      # never shared between writers
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(conv, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)

    def new(self, title: str | None = None) -> dict:
        conv = {"id": "c" + uuid.uuid4().hex[:12], "title": title or "New conversation", "created": _now(), "updated": _now(),
                "turns": [], "working": None, "titled": bool(title)}
        self._write(conv)
        self.current = conv["id"]
        return conv

    def get(self, cid: str) -> dict:
        return self._read(cid)

    def list(self) -> list[dict]:
        out = []
        for p in self.root.glob("c*.json"):
            try:
                c = json.loads(p.read_text())
                out.append({"id": c["id"], "title": c["title"], "created": c["created"], "updated": c["updated"], "turns": len(c["turns"])})
            except (OSError, ValueError, KeyError):
                continue
        return sorted(out, key=lambda c: -c["updated"])

    def latest(self) -> dict | None:
        items = self.list()
        return self._read(items[0]["id"]) if items else None

    @_locked
    def add_turn(self, cid: str, turn: dict, working: dict | None = None) -> None:
        c = self._read(cid)
        c["turns"] = (c["turns"] + [turn | {"n": len(c["turns"]) + 1, "time": _now()}])[-MAX_TURNS:]
        c["updated"] = _now()
        if working is not None:
            c["working"] = working
        if not c.get("titled") and turn.get("question"):
            c["title"] = re.sub(r"\s+", " ", turn["question"]).strip()[:48] or c["title"]
            c["titled"] = True
        self._write(c)

    @_locked
    def add_spoken(self, cid: str, spoken: list[str], interrupted: bool) -> bool:
        """What was actually said aloud for the latest turn, and whether it was cut short. The wording is what the runtime
        reports having spoken; it is not evidence and is never used as a source of figures."""
        c = self._read(cid)
        if not c["turns"] or "spoken" in c["turns"][-1]:
            return False
        c["turns"][-1]["spoken"] = [str(x)[:600] for x in spoken[:40]]
        c["turns"][-1]["interrupted"] = bool(interrupted)
        self._write(c)
        return True

    @_locked
    def rename(self, cid: str, title: str) -> dict:
        c = self._read(cid)
        c["title"], c["titled"], c["updated"] = (title.strip()[:80] or c["title"]), True, _now()
        self._write(c)
        return c

    def delete(self, cid: str) -> None:
        self._path(cid).unlink(missing_ok=True)
        if self.current == cid:
            self.current = None

    @_locked
    def redact(self, name: str, source_id: str, version_ids: list[str], scrub_working) -> int:
        """A document was removed: delete what was stored from it, in every conversation. A turn goes when it cites the
        document or names it, and so do the calculator, chat and suggestion turns that follow it (their figures may come
        from it) until the next answer from a document. The user's own question stays. `scrub_working(dict) -> dict`
        removes the document from the saved evidence state. Returns the number of turns redacted."""
        def cites(t):
            for c in t.get("citations") or []:
                if c.get("evidence_version_id") in version_ids:
                    return True
                if c.get("source_display_name") == name and c.get("source_id", source_id) == source_id:
                    return True
            return False

        done = 0
        for item in self.list():
            try:
                c = self._read(item["id"])
            except KeyError:
                continue
            tainted, changed = False, False
            for i, t in enumerate(c["turns"]):
                if t.get("removed"):
                    continue
                said = f"{t.get('answer', '')} {' '.join(t.get('spoken') or [])}"
                hit = cites(t) or name in said
                if not hit and t.get("route") == "documents":
                    tainted = False
                if hit or (tainted and t.get("route") in ("calc", "chat", "control")):
                    keep = {k: t[k] for k in ("question", "route", "n", "time") if k in t}
                    c["turns"][i] = keep | {"asked": t.get("question", ""), "answer": REMOVED, "abstained": True,
                                            "citations": [], "removed": True}
                    tainted, changed, done = True, True, done + 1
            if c.get("working") is not None:
                clean = scrub_working(c["working"])
                changed, c["working"] = changed or clean != c["working"], clean
            if changed:
                self._write(c)
        return done

    def search(self, query: str) -> list[dict]:
        q = query.strip().lower()
        if not q:
            return self.list()
        hits = []
        for item in self.list():
            try:
                c = self._read(item["id"])
            except KeyError:
                continue
            blob = " ".join([c["title"]] + [f"{t.get('question', '')} {t.get('answer', '')}" for t in c["turns"]]).lower()
            if q in blob:
                hits.append(item)
        return hits
