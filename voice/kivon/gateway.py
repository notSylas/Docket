"""KIVON gateway: speaks docketd's own HTTP-over-Unix-socket API, so typed and spoken clients share one router.
Document questions are relayed to docketd and its reply is passed back byte for byte."""
import argparse, datetime, json, os, pathlib, re, select, socket, socketserver, sys, threading, time, uuid
from http.server import BaseHTTPRequestHandler
from urllib.parse import quote

from . import intent as I, privacy, web
from .places import resolve
from .common import CONFIG, AUDIT, Cancelled, llm, now
from .followups import explicit_followup
from .context import Working, edited_answer, match_measure, _month_list
from .conversation_style import STYLES, style, unclear
from .relevance import depends_on_context
from .conversations import Store, refs
from .wire import _chunks, _split_response, _payload
from .tasks import Tasks
from .router import Route, route, strip_wake
from .tools import Calculator, Weather, evaluate, expression

FORGET = re.compile(r"^\s*(?:ok(?:ay)?[, ]+|alright[, ]+|please[, ]+)*(?:forget|never ?mind|disregard|scrap|drop|ignore)\s+(?:that|it|this|the (?:last |previous )?(?:calculation|question|answer|figures?))\b[^?]*[.!]?\s*$", re.I)
YES = r"^\s*(yes|yeah|yep|sure|go ahead|do it|please do)\b[\s,.!]*(please|go ahead|do it)?[\s.!]*$"      # "okay" alone never approves
NO = r"^\s*(no|nope|don't|do not|cancel|stop)\b(?:[\s,.!]+(?:thanks|thank you|please|don't|do not|search(?:ing)?|that|it|the search))*[\s.!]*$"   # a refusal and nothing else

PENDING_TTL = 120.0      # seconds an unanswered permission question stays answerable


GONE = "The source of this answer is no longer available in your library, so the answer is not shown."
CHANGED = "The source of this answer has changed since it was given. Ask again to get an answer from the current version."


def withheld(turn: dict, live: dict | None) -> str | None:
    """Why a stored answer may not be shown again, or None when it may."""
    cited = [c.get("source_display_name") for c in turn.get("citations") or [] if not str(c.get("label", "")).startswith("[web")]
    cited = [n for n in cited if n and not n.startswith(("http:", "https:"))]
    if not cited or turn.get("route") in ("web", "weather"):
        return None
    if live is None:
        return "Your library cannot be checked right now, so this earlier answer is not shown."
    if any(n not in live for n in cited):
        return GONE
    for n in cited:
        try:
            if live[n] and datetime.datetime.fromisoformat(live[n]).timestamp() > float(turn.get("time", 0)) + 1:
                return CHANGED
        except (TypeError, ValueError):
            continue
    return None


EMPTY_LIBRARY = "I don't have any indexed documents yet. Import a document in Docket, and I'll help you with it."


def result(answer, abstained=False, reason=None, **extra):
    out = {"answer": answer, "abstained": abstained, "citations": [], **extra}
    if reason:
        out["abstention_reason"] = reason
    return out


def arithmetic(text: str, previous) -> str | None:
    """A full sum, or one operation on the last result ("double that", "divide it by two"). Code does the maths."""
    if expr := expression(text):
        return expr
    if previous is None:
        return None
    low = re.sub(r"\b(two|three|four|five|ten)\b", lambda m: str({"two": 2, "three": 3, "four": 4, "five": 5, "ten": 10}[m[1]]), text.lower())
    if re.search(r"\bdouble\b", low):
        return f"{previous}*2"
    if re.search(r"\bhalve\b|\bhalf of\b", low):
        return f"{previous}/2"
    if m := re.search(r"\b(add|plus|subtract|minus|multiply|times|divide)\b\D*?(\d+(?:\.\d+)?)", low):
        op = {"add": "+", "plus": "+", "subtract": "-", "minus": "-", "multiply": "*", "times": "*", "divide": "/"}[m[1]]
        return f"{previous}{op}{m[2]}"
    return None


def upstream(sock_path, method, path, body=b"", accept="application/json"):
    s = socket.socket(socket.AF_UNIX)
    s.connect(str(sock_path))
    s.sendall(f"{method} {path} HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/json\r\nAccept: {accept}\r\n"
              f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body)
    return s


def upstream_call(sock_path, method, path, body=b"") -> tuple[int, bytes]:
    import http.client
    s = upstream(sock_path, method, path, body)
    s.settimeout(600)
    r = http.client.HTTPResponse(s)
    r.begin()
    data = r.read()
    s.close()
    return r.status, data


def upstream_json(sock_path, method, path, body=b""):
    status, data = upstream_call(sock_path, method, path, body)
    if status != 200:
        raise RuntimeError(f"daemon {status}: {data[:200]!r}")
    return json.loads(data)


_FILLER = re.compile(
    r"^\s*(?:(?:how (?:can|may) i (?:assist|help)(?: you)?(?: today)?|is there anything (?:else )?(?:i can|you need|you'd like)[^.?!]*|"
    r"(?:please )?let me know (?:if|how|what|more)[^.?!]*|(?:please )?(?:provide|share|give me) (?:more|some|a bit more) (?:context|details|information)[^.?!]*|"
    r"i'?m here (?:to help|for you|if you need)[^.?!]*|feel free to (?:ask|let me know)[^.?!]*|what can i (?:do|help)[^.?!]*|"
    r"based on the available information[^.?!]*|i hope that helps[^.?!]*)[.?!]*)\s*$", re.I)


def without_filler(text: str) -> str:
    """Generic closers ("How can I assist you today?") are not part of an answer. The first sentence always stays."""
    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    kept = [p for i, p in enumerate(parts) if i == 0 or not _FILLER.match(p)]
    return " ".join(kept) if kept else text


class Assistant:
    """One user, one conversation: the previous route, an unanswered permission question and the mode."""

    def __init__(self, docketd, mode, provider=None, understanding=None, store: Store | None = None):
        self.docketd, self.mode = docketd, mode
        self.scrub_logs: list[str] = []       # logs holding answer text; emptied when a document is removed
        self.store, self.conv = store, None
        self.understanding = understanding or CONFIG["conversation"].get("understanding", "model")
        self.state = I.State()
        self.place = None                     # last resolved weather place
        self.value = None                     # last calculator result
        self.provider = provider
        self.previous: Route | None = None
        self.pending: dict | None = None      # a web query waiting for the user's yes
        self.forgotten: set[str] = set()      # earlier questions the user told us to drop
        self.document_turns: set[str] = set()  # only these questions may be history for the document engine
        self.general_turns: list[tuple[str, str]] = []
        self.unhelpful: set[str] = set()      # document questions that got no answer: they only mislead the next one
        self.working = Working()              # evidence rows, recent operations and offers of this conversation
        self.lock = threading.Lock()
        if store is not None:
            self.restore(store.latest())

    # ---- conversations: one is current; its turns, working state and permitted history belong to it alone ----
    def restore(self, conv: dict | None) -> dict:
        """Make `conv` the current conversation (a new one when None). Nothing carries over from the previous one."""
        if self.store is None:
            return {}
        conv = conv or self.store.new()
        self.conv = self.store.current = conv["id"]
        self.working = Working.from_dict(conv.get("working"))
        self.forgotten, self.general_turns, self.pending, self.previous = set(), [], None, None
        self.document_turns = {t.get("question", "") for t in self.permitted_turns(conv.get("turns", []))
                               if t.get("route") == "documents" and not t.get("withheld")}
        self.state = I.State()
        self.general_turns = [(t.get("question", ""), t.get("answer", "")[:3000]) for t in conv.get("turns", [])
                              if t.get("route") in ("chat", "weather", "calc", "web")][-6:]
        self.unhelpful = {t.get("question", "") for t in conv.get("turns", []) if t.get("abstained")}
        return conv

    def record(self, conv_id: str | None, turn: dict) -> None:
        if self.store is None or conv_id is None:
            return
        try:
            self.store.add_turn(conv_id, turn, self.working.to_dict() if conv_id == self.conv else None)
        except (KeyError, OSError):
            pass

    def conversations(self, body: dict) -> dict:
        """The conversation commands of the desktop. Runs between turns (the caller holds the assistant lock)."""
        st, action = self.store, body.get("action", "list")
        if st is None:
            return {"error": "conversations are not stored in this configuration"}
        try:
            if action == "new":
                self.restore(st.new())
            elif action == "switch":
                self.restore(st.get(body["id"]))
            elif action == "rename":
                st.rename(body["id"], str(body.get("title", "")))
            elif action == "delete":
                st.delete(body["id"])
                if body["id"] == self.conv:
                    self.restore(st.latest())
            elif action == "search":
                query = str(body.get("query", "")).strip().lower()
                # A match inside an answer that may no longer be shown is not a match.
                hits = [h for h in st.search(query) if not query or query in h["title"].lower() or any(
                    query in f"{t.get('question', '')} {t.get('answer', '')}".lower() for t in self.permitted_turns(st.get(h["id"])["turns"]))]
                return {"current": self.conv, "conversations": hits}
        except (KeyError, TypeError):
            return {"error": "no such conversation"}
        self.finish_removal()
        cur = st.get(self.conv) if self.conv else None
        return {"current": self.conv, "conversations": st.list(), "turns": self.permitted_turns((cur or {}).get("turns", [])),
                "title": (cur or {}).get("title")}

    def live(self) -> dict | None:
        """Documents that can be used as evidence right now: name -> when it was indexed. A revoked, missing, failed or replaced
        source is still listed by the daemon (as `unavailable`), so the status decides. None when the daemon cannot say."""
        try:
            docs = upstream_json(self.docketd, "GET", "/v1/documents?limit=500")["documents"]
            return {d["name"]: d.get("indexed_at") for d in docs if d.get("status", "ready") == "ready"}
        except (OSError, RuntimeError, KeyError, ValueError, TypeError):
            return None

    def names(self):
        return list(self.live() or {})

    def permitted_turns(self, turns: list[dict]) -> list[dict]:
        """Stored answers are shown again only while every source they cited is still usable and unchanged since."""
        if not any(t.get("citations") for t in turns):
            return turns
        live = self.live()
        out = []
        for t in turns:
            why = withheld(t, live)
            if why:
                t = {k: v for k, v in t.items() if k != "spoken"} | {"answer": why, "citations": [], "withheld": True, "abstained": True}
            out.append(t)
        return out

    def library_size(self):
        """Documents the library holds; None when the daemon cannot say (that is then the daemon's error, not an empty library)."""
        try:
            return int(upstream_json(self.docketd, "GET", "/v1/documents")["total"])
        except (OSError, RuntimeError, KeyError, ValueError, TypeError):
            return None

    # ---- removing a document: the daemon removes it, then everything stored from it here goes too ----------------------
    def _pending(self) -> pathlib.Path | None:
        return self.store.root / "pending-removal.json" if self.store else None

    def remove_document(self, document_id: str) -> tuple[int, dict]:
        """Called with the assistant lock held, so no turn is being recorded meanwhile. (status, reply body)."""
        try:
            found = upstream_json(self.docketd, "GET", f"/v1/documents?ids={quote(document_id, safe='')}")["documents"]
        except (OSError, RuntimeError, KeyError, ValueError, TypeError):
            found = []
        doc = found[0] if found else None
        note = self._pending()
        if note and doc:                                     # survives a crash between the removal and the redaction
            note.write_text(json.dumps({"document_id": document_id, "name": doc["name"], "source_id": doc["source_id"]}))
            note.chmod(0o600)
        try:
            status, reply = upstream_call(self.docketd, "POST", "/v1/documents/remove",
                                          json.dumps({"document_id": document_id}).encode())
            body = json.loads(reply)
        except (OSError, RuntimeError, ValueError):
            return 503, {"error": {"code": "unavailable", "message": "the library service did not answer"}}
        if status != 200:
            self.finish_removal()
            return status, body
        redacted = self.forget_document(body["name"], body["source_id"], body.get("version_ids", []))
        if note:
            note.unlink(missing_ok=True)
        return 200, {"outcome": "removed", "name": body["name"], "original_kept": body.get("original_kept", True),
                     "redacted_turns": redacted}

    def forget_document(self, name: str, source_id: str, version_ids: list[str]) -> int:
        def scrub(saved: dict) -> dict:
            working = Working.from_dict(saved)
            working.revalidate([n for n in (self.names() or []) if n != name])
            return working.to_dict()

        done = self.store.redact(name, source_id, version_ids, scrub) if self.store else 0
        if self.store and self.conv:
            self.restore(self.store.get(self.conv))          # drops history, offers, snippets and remembered evidence
        self.value = None                                    # the calculator may hold a figure from the document
        for log in self.scrub_logs:
            for held in (log, f"{log}.1"):     # the voice program keeps one earlier session beside its log
                try:
                    os.truncate(held, 0)
                except OSError:
                    pass
        return done

    def finish_removal(self) -> None:
        """After a restart, or a removal that reported failure: redact if the document is in fact gone."""
        note = self._pending()
        if not note or not note.is_file():
            return
        try:
            want = json.loads(note.read_text())
            listed = upstream_json(self.docketd, "GET", f"/v1/documents?ids={quote(want['document_id'], safe='')}")["documents"]
        except (OSError, RuntimeError, KeyError, ValueError, TypeError):
            return                                           # still unknown: try again later
        if not listed:
            self.forget_document(want["name"], want["source_id"], [])
        note.unlink(missing_ok=True)

    def filtered(self, request: dict) -> dict:
        """What the document engine may be told about earlier turns. Web and chat turns never reach it, turns that found nothing
        are left out, and none are sent with a question that stands on its own, unless it is still about the passage under
        discussion: earlier talk must not steer an unrelated question."""
        said = request["question"]
        about_table = bool(self.working.ops) and self.working.recent == "table" and match_measure(
            said, [c for cols in self.working.rows.values() for c in cols]) is not None
        same_passage = self.working.recent == "prose" and not about_table and not _month_list(said)
        history = [t for t in request.get("history", [])
                   if t.get("question") in self.document_turns and t.get("question") not in self.unhelpful]
        if not (depends_on_context(said) or same_passage):
            history = []
        out = {k: v for k, v in request.items() if k != "history"}
        if history:
            out["history"] = history
        return out

    def decide(self, request: dict, cancel) -> Route:
        import re
        question = request["question"]
        self.forgotten.discard(question)
        if FORGET.match(strip_wake(question) or question):
            self.pending = None
            if re.search(r"calculation|comparison|figures?|result", question, re.I) and self.working.drop_last():
                return Route("context", "Okay, I've dropped that calculation.", {}, "rule")
            self.forgotten |= {t.get("question", "") for t in request.get("history", [])} | set(self.document_turns)
            self.working.forget()
            return Route("control", question, {"do": "forget"}, "rule")
        if self.pending:
            pending, self.pending = self.pending, None       # one question, one answer: whatever is said, it is used up
            expired = time.monotonic() - pending.pop("at", float("-inf")) > PENDING_TTL
            if expired and (re.match(YES, question, re.I) or re.match(NO, question, re.I)):
                return Route("control", question, {"do": "expired"}, "permission")
            if not expired and re.match(YES, question, re.I):
                name = pending.get("tool", "hybrid")
                return Route(name, question, pending | {"approved": True, "decision": "allow"}, "permission")
            if not expired and re.match(NO, question, re.I):
                return Route("control", question, {"do": "declined"}, "permission")
        # Follow-ups that depend on the conversation are settled from the working state before any model is asked.
        got = self.working.resolve(strip_wake(question) or question, self.names())
        if got and "say" in got:
            return Route("context", got["say"], {}, "context")
        if got:
            return Route("documents", got["ask"], {"note": got.get("note"), "derive": got.get("derive")}, "context")
        if self.understanding == "keywords":
            return route(question, self.previous, self.names(), cancel=cancel)
        return self.understood(question, cancel)

    def understood(self, question, cancel) -> Route:
        import re
        names = self.names()
        it = I.understand(question, self.state, names, cancel=cancel)
        decision = I.authorize(it, question, self.state, names)
        cap = I.effective(it, decision)
        text = strip_wake(question) or question.strip()
        # A private-mode "web" guess the user did not ask for would only be refused. The library is the one place that can
        # answer ("what is the price of a masala chai?" is in the menu), and it abstains when it cannot.
        if self.mode == "private" and cap == "web" and not re.search(I.WEB_CUE, text.lower()):
            cap = "documents"
        previous_query = self.state.last.public_search_query if self.state.last else ""
        I.remember(self.state, it, question, decision)
        args = {"intent": it, "decision": decision}
        if cap == "control":
            rule = route(question, None, names, model=lambda *_, **__: "documents")
            args |= rule.args if rule.name == "control" else {"do": "cancel" if it.turn_type == "cancellation" else "attention"}
        elif cap == "calculator":
            cap, args["expression"] = "calc", arithmetic(text, self.value)
        elif cap == "weather":
            args["day"] = it.day or "now"
            found = resolve(f"in {it.location}") if it.location else None
            # A place the user just named is never swapped for the previous one because it could not be found.
            if it.location and not found:
                args["unknown"] = it.location
            args["place"] = found or (self.place if not it.location and it.turn_type in ("followup", "correction") else None)
        elif cap == "web":
            args["query"] = I.checked_query(it, text, self.state) or previous_query
        return Route(cap, text, args, it.by)

    # ---- capabilities -------------------------------------------------------------------------------------------
    def control(self, r: Route):
        do, name = r.args["do"], CONFIG["identity"]["name"]
        if do == "cancel":
            return result("Okay.")
        if do == "sleep":
            return result("Going to sleep.", reason="KIVON_SLEEP")
        if do == "forget":
            # Nothing is deleted from the library; only the conversation's working context is dropped.
            self.state, self.previous, self.value = I.State(), None, None
            self.document_turns.clear()
            self.general_turns.clear()
            return result("Okay, I've dropped that.")
        if do == "expired":
            return result("That question has expired, so I have not searched for anything. Ask again if you still want it.")
        if do == "declined":
            return result("Okay. I have not searched for anything.")
        if do == "attention":
            return result("I'm listening.")
        if do == "status":
            return result(f"I'm in {self.mode} mode.")
        want = r.args["mode"]
        order = ["private", "connected", "hybrid"]
        if order.index(want) > order.index(self.mode):
            # Widening network access is a decision for the keyboard, not for whatever the microphone picks up.
            return result(f"I can only switch to {want} mode from the keyboard, when {name} is started with that mode.",
                          abstained=True, reason="MODE_WIDENING")
        self.mode = want
        return result(f"Now in {want} mode.")

    def inventory(self, request):
        docs = upstream_json(self.docketd, "GET", "/v1/documents")["documents"]
        want = (request.get("scope") or {}).get("source_id")
        docs = [d for d in docs if (not want or d.get("source_id") == want) and d.get("status", "ready") == "ready"]
        if not docs:
            return result("There are no documents in the library yet. Import a document in Docket, and I will help you with it.")
        names = sorted(d["name"] for d in docs)
        return result(f"There are {len(names)} documents.\n" + "\n".join(f"- {n}" for n in names))

    def chat(self, question, cancel):
        if (ask := unclear(question, bool(self.general_turns))):
            return result(ask)
        ident = CONFIG["identity"]
        instruction, budget = STYLES[style(question)]
        system = (f"You are {ident['name']}, a {ident['personality']} personal assistant running locally. {instruction} "
                  "Answer the latest message; earlier turns are context only when it refers to them. Never invent facts, and do not claim "
                  "feelings, experiences or abilities you do not have. If the user greets you or asks how you are, answer in one short, "
                  "plain sentence. Do not ask how you can help and do not offer further help. You cannot see the user's documents or the "
                  "internet in this reply; if the question needs either, say so.")
        msgs = [{"role": "system", "content": system}]
        for q, a in self.general_turns[-6:]:  # includes weather, web and calculator replies
            msgs += [{"role": "user", "content": q}, {"role": "assistant", "content": a}]
        answer = llm(msgs + [{"role": "user", "content": question}], None, cancel, budget)
        return result(without_filler(answer))

    def public_search(self, query, cancel):
        try:
            return web.research(query, self.provider or web.provider(), cancel)
        except web.SearchUnavailable as e:
            return result(f"I couldn't reach the search service ({e}), so I have no current information.", True,
                          "SEARCH_UNAVAILABLE")

    def offline(self):
        return result("I'm in private mode, so I can't look that up online. Start me in connected mode to allow it.",
                      True, "PRIVATE_MODE")

    def web(self, r: Route, cancel):
        if self.mode == "private":
            return self.offline()
        try:
            query = privacy.search_query(r.args.get("query") or r.text, self.names(), r.args.get("follows", ""), r.args.get("fragment", ""))
        except privacy.Refused as e:
            return result(f"I won't send that to a search engine because {e}. Ask it as a public question.", True,
                          "QUERY_REFUSED")
        r.args["query"] = query
        if r.args.get("decision") == "ask":
            self.pending = {"tool": "web", "query": query, "at": time.monotonic()}
            return result(f"Shall I search the web for: \"{query}\"? Say yes or no.", True, "NEEDS_PERMISSION")
        return self.public_search(query, cancel)

    def weather(self, r: Route, cancel):
        if self.mode == "private":
            return self.offline()
        if r.args.get("unknown"):
            return result(f"I couldn't find a place called {r.args['unknown']}. Which city is it near?", True, "UNKNOWN_PLACE")
        place = r.args.get("place") or CONFIG["network"]["default_location"]
        day = r.args.get("day", "now")
        if r.args.get("decision") == "ask":
            self.pending = {"tool": "weather", "place": place, "day": day, "at": time.monotonic()}
            return result("Shall I check the weather online? Only the location is sent. Say yes or no.", True, "NEEDS_PERMISSION")
        if not place:
            return result("Which city?", True, "NEED_PLACE")
        self.place = resolve(place) if isinstance(place, str) else place
        try:
            return Weather().run({"place": place, "day": day}, cancel)
        except Exception as e:
            if isinstance(e, Cancelled):
                raise
            return result("I couldn't reach the weather service, so I have no current reading.", True, "WEATHER_UNAVAILABLE")

    def hybrid(self, r: Route, request, cancel):
        """Private and public evidence are gathered separately and shown separately; figures are never merged by a model."""
        if self.mode != "hybrid":
            why = "private" if self.mode == "private" else "connected"
            return result(f"Comparing your documents with public information needs hybrid mode. I'm in {why} mode.", True,
                          "NEEDS_HYBRID")
        if not r.args.get("approved"):
            names = self.names()
            prompt = ("Rewrite the request as a short public web search query about the public side only. Remove every name, "
                      "figure and detail that belongs to the user or their organisation. Reply with the query only.")
            q = llm([{"role": "system", "content": prompt}, {"role": "user", "content": r.text}], None, cancel, 40).strip(' "')
            try:
                q = privacy.search_query(q, names)
                if set(web.numbers(q)) - set(web.numbers(r.text)):
                    raise privacy.Refused("the rewritten query added figures")
            except privacy.Refused as e:
                return result(f"I couldn't form a safe public query because {e}.", True, "QUERY_REFUSED")
            self.pending = {"query": q, "question": r.text, "scope": request.get("scope"), "at": time.monotonic()}
            return result(f"To compare, I would search the web for: \"{q}\". Nothing else is sent. Say yes to go ahead, or no.",
                          True, "NEEDS_PERMISSION")
        private = upstream_json(self.docketd, "POST", "/v1/ask",
                                json.dumps({"question": r.args["question"], "scope": r.args.get("scope")}).encode())
        if cancel.is_set():
            raise Cancelled
        public = self.public_search(r.args["query"], cancel)
        cites = list(private.get("citations", []))
        text = public["answer"]
        for c in public.get("citations", []):
            new = f"[web {c['label'].strip('[]')}]"
            text = text.replace(c["label"], new)
            cites.append(c | {"label": new})
        return {"answer": f"From your documents: {private['answer']}\nFrom the web: {text}", "citations": cites,
                "abstained": private.get("abstained", False) and public["abstained"],
                "warning_codes": private.get("warning_codes", []) + public.get("warning_codes", [])}

    def answer(self, r: Route, request, cancel) -> dict:
        question = request["question"]
        if r.name == "control":
            return self.control(r)
        if r.name == "context":
            return result(r.text)
        if r.name == "calc":
            if not r.args.get("expression"):
                return result("I couldn't work out the sum. Say it with the numbers.", True, "NO_EXPRESSION")
            out = Calculator().run(r.args, cancel)
            if not out["abstained"]:
                self.value = evaluate(r.args["expression"])
            return out
        if r.name == "inventory":
            return self.inventory(request)
        if r.name == "chat":
            return self.chat(r.text, cancel)
        if r.name == "weather":
            return self.weather(r, cancel)
        if r.name == "web":
            return self.web(r, cancel)
        return self.hybrid(r, request, cancel)


class _NoteInjector:
    """Puts one sentence in front of the answer (and a derived line after it) inside the final `result` event of a chunked event
    stream. Everything else passes through unchanged; a reply it cannot parse is forwarded as it came."""

    def __init__(self, note: str | None, derive: dict | None = None):
        self.note, self.derive, self.raw, self.text, self.state = note, derive, b"", b"", "head"

    def _block(self, block: bytes) -> bytes:
        if block.startswith(b"event: result"):
            try:
                lines = block.split(b"\n")
                i = next(i for i, l in enumerate(lines) if l.startswith(b"data: "))
                data = json.loads(lines[i][6:])
                if isinstance(data.get("answer"), str) and not data.get("abstained"):
                    data["answer"] = edited_answer(data["answer"], self.note, self.derive, False)
                    data["context_note"] = self.note
                    lines[i] = b"data: " + json.dumps(data).encode()
                    return b"\n".join(lines)
            except (StopIteration, ValueError, UnicodeDecodeError):
                pass
        return block

    @staticmethod
    def _chunk(data: bytes) -> bytes:
        return b"%x\r\n" % len(data) + data + b"\r\n" if data else b""

    def feed(self, chunk: bytes) -> bytes:
        self.raw += chunk
        out = b""
        if self.state == "head":
            parts = _split_response(self.raw)
            if parts is None:
                return b""
            head, self.raw = parts
            out = head + b"\r\n\r\n"
            self.state = "chunked" if b"transfer-encoding: chunked" in head.lower() else "plain"
        if self.state == "plain":
            out, self.raw = out + self.raw, b""
            return out
        pieces, self.raw, done = _chunks(self.raw)
        for piece in pieces:
            self.text += piece
            while (i := self.text.find(b"\n\n")) >= 0:
                out += self._chunk(self._block(self.text[:i]) + b"\n\n")
                self.text = self.text[i + 2:]
        if done:
            out += self._chunk(self.text) + b"0\r\n\r\n"
            self.text = b""
        return out

    def flush(self) -> bytes:
        return b""


def parse_result(raw: bytes) -> dict | None:
    """The engine's final answer (abstained, citations) from what it sent."""
    text = _payload(raw).decode("utf-8", "replace")
    if "event: result" in text:
        for block in text.split("\n\n"):
            if block.startswith("event: result"):
                for line in block.split("\n"):
                    if line.startswith("data: "):
                        try:
                            return json.loads(line[6:])
                        except ValueError:
                            return None
        return None
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) and "citations" in data else None
    except ValueError:
        return None


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *_):
        pass

    def reply(self, status, body: bytes, kind="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def relay(self, method, body=b"", tap: bytearray | None = None, note: str | None = None, derive: dict | None = None):
        """Bytes both ways until either side closes; a client that hangs up cancels the daemon's work.
        `tap` collects what the daemon sent (bounded) so the conversation can learn from the evidence it cited; `note` is a
        sentence put in front of the final answer (event-stream replies only)."""
        s = upstream(self.server.assistant.docketd, method, self.path, body, self.headers.get("Accept") or "*/*")
        rewrite = _NoteInjector(note, derive) if (note or derive) else None
        try:
            while True:
                ready, _, _ = select.select([s, self.connection], [], [])
                if self.connection in ready and not self.connection.recv(1, socket.MSG_PEEK):
                    return
                if s in ready:
                    chunk = s.recv(65536)
                    if not chunk:
                        if rewrite:
                            self.connection.sendall(rewrite.flush())
                        return
                    if tap is not None and len(tap) < 4_000_000:
                        tap.extend(chunk)
                    self.connection.sendall(rewrite.feed(chunk) if rewrite else chunk)
        finally:
            s.close()
            self.close_connection = True

    def do_GET(self):
        a = self.server.assistant
        if self.path == "/v1/kivon":
            return self.reply(200, json.dumps({"mode": a.mode, "identity": CONFIG["identity"], "audit": str(AUDIT)}).encode())
        parts = self.path.split("?")[0].strip("/").split("/")
        if len(parts) == 4 and parts[:2] == ["v1", "tasks"] and parts[3] == "events" and (task := self.server.tasks.get(parts[2])):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            try:
                self.server.tasks.stream(task, lambda b: (self.wfile.write(b), self.wfile.flush()))
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            self.close_connection = True
            return
        if self.path.startswith("/v1/kivon/conversations"):
            with a.lock:
                cid = self.path.rstrip("/").rsplit("/", 1)[-1]
                body = {"action": "list"} if cid == "conversations" else {"action": "list"}
                out = a.conversations(body)
                if cid != "conversations" and a.store is not None:
                    try:
                        out = {"conversation": a.store.get(cid)}
                    except KeyError:
                        out = {"error": "no such conversation"}
            return self.reply(404 if "error" in out else 200, json.dumps(out).encode())
        self.relay("GET")

    def do_POST(self):
        a = self.server.assistant
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        parts = self.path.split("?")[0].strip("/").split("/")
        if self.path.split("?")[0] == "/v1/tasks":
            try:
                req = json.loads(body or b"{}")
                made = self.server.tasks.create(req) if isinstance(req, dict) else None
            except ValueError:
                made = None
            if made is not None:
                return self.reply(202, json.dumps(made).encode())
            return self.relay("POST", body)
        if len(parts) == 4 and parts[:2] == ["v1", "tasks"] and parts[3] == "cancel":
            done = self.server.tasks.cancel(parts[2])
            if done is not None:
                return self.reply(200, json.dumps(done).encode())
            return self.relay("POST", body)
        if self.path == "/v1/kivon/spoken":
            try:
                req = json.loads(body or b"{}")
                assert isinstance(req["spoken"], list) and all(isinstance(x, str) for x in req["spoken"])
            except (ValueError, KeyError, TypeError, AssertionError):
                return self.reply(400, b'{"error":"bad request"}')
            with a.lock:
                done = bool(a.store and a.conv and a.store.add_spoken(a.conv, req["spoken"], bool(req.get("interrupted"))))
            return self.reply(200, json.dumps({"stored": done}).encode())
        if self.path == "/v1/kivon/conversations":
            try:
                req = json.loads(body or b"{}")
                assert isinstance(req, dict)
            except (ValueError, AssertionError):
                return self.reply(400, b'{"error":"bad request"}')
            with a.lock:
                out = a.conversations(req)
            return self.reply(404 if "error" in out else 200, json.dumps(out).encode())
        if self.path == "/v1/documents/remove":
            try:
                req = json.loads(body or b"{}")
                assert isinstance(req.get("document_id"), str) and 0 < len(req["document_id"]) <= 100
            except (ValueError, AssertionError, AttributeError):
                return self.reply(400, b'{"error":{"code":"bad_request","message":"invalid removal request"}}')
            with a.lock:
                status, out = a.remove_document(req["document_id"])
                self.server.tasks.forget_finished()
            return self.reply(status, json.dumps(out).encode())
        if self.path == "/v1/evidence/get":
            # The desktop knows its questions by the gateway's task ids; the daemon authorizes by its own.
            try:
                req = json.loads(body)
                task = self.server.tasks.get(req["task_id"])
                if task is not None and task.daemon_id:
                    body = json.dumps(req | {"task_id": task.daemon_id}).encode()
            except (ValueError, KeyError, TypeError):
                pass
            return self.relay("POST", body)
        if self.path != "/v1/ask":
            return self.relay("POST", body)
        try:
            request = json.loads(body)
            assert isinstance(request["question"], str) and len(request["question"]) <= 20000
        except (ValueError, KeyError, TypeError, AssertionError):
            return self.reply(400, b'{"error":{"code":"bad_request","message":"bad request","request_id":"kivon"}}')
        cancel = threading.Event()
        started = time.monotonic()
        with a.lock:
            box = {}
            conv_id = a.conv                    # a late answer belongs to the conversation it was asked in

            def work():
                try:
                    box["route"] = r = a.decide(request, cancel)
                    if r.name == "documents" and a.library_size() == 0:
                        box["result"] = result(EMPTY_LIBRARY, True, "EMPTY_LIBRARY")
                    elif r.name != "documents":
                        box["result"] = a.answer(r, request, cancel)
                except Cancelled:
                    pass
                except Exception as e:
                    box["error"] = f"{type(e).__name__}: {e}"

            t = threading.Thread(target=work, daemon=True)
            t.start()
            while t.is_alive():
                t.join(0.05)
                ready, _, _ = select.select([self.connection], [], [], 0)
                if ready and not self.connection.recv(1, socket.MSG_PEEK):
                    cancel.set()
                    t.join(30)
                    return
            r = box.get("route")
            if r is not None:
                self.server.log(r, a.mode, time.monotonic() - started)
                if r.name != "control":
                    a.previous = r
                if r.name in ("chat", "weather", "calc", "web") and "result" in box:
                    a.general_turns.append((request["question"], box["result"]["answer"][:3000]))
                if "result" in box:
                    done = box["result"]
                    a.record(conv_id, {"question": request["question"], "asked": r.text, "route": r.name, "answer": done.get("answer", ""),
                                       "abstained": bool(done.get("abstained")), "citations": refs(done.get("citations"))})
            if r is not None and r.name == "documents" and "result" not in box:
                a.document_turns.add(request["question"])
                # Untouched when there is nothing to remove, so the daemon sees exactly what the client sent.
                send = a.filtered(request)
                # "the difference between them", made explicit from the user's own earlier questions (never from an answer).
                asked = explicit_followup(r.text, [q for t in request.get("history", []) if (q := t.get("question", "")) not in a.forgotten]) or r.text
                clean = body if send == request and asked == request["question"] else json.dumps(send | {"question": asked}).encode()
                tap = bytearray()
                streamed = "text/event-stream" in (self.headers.get("Accept") or "")
                note, derive = (r.args.get("note"), r.args.get("derive")) if streamed else (None, None)
                try:
                    return self.relay("POST", clean, tap=tap, note=note, derive=derive)
                finally:
                    got = parse_result(bytes(tap))
                    if got is not None:
                        if got.get("abstained"):
                            a.unhelpful.add(request["question"])
                        if conv_id == a.conv:
                            a.working.observe(asked, bool(got.get("abstained")), got.get("citations") or [])
                        text = edited_answer(got.get("answer", ""), note, derive, bool(got.get("abstained")))
                        a.record(conv_id, {"question": request["question"], "asked": asked, "route": "documents", "answer": text,
                                           "abstained": bool(got.get("abstained")), "citations": refs(got.get("citations"))})
        rid = uuid.uuid4().hex[:12]
        if "result" not in box:
            err = {"error": {"code": "kivon_failed", "message": box.get("error", "cancelled"), "request_id": rid}}
            return self.reply(500, json.dumps(err).encode())
        out = box["result"] | {"timings": {"total_s": round(time.monotonic() - started, 3)}}
        if "text/event-stream" not in (self.headers.get("Accept") or ""):
            return self.reply(200, json.dumps(out).encode())
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("x-request-id", rid)
        self.end_headers()
        self.wfile.write(f"event: result\ndata: {json.dumps(out)}\n\n".encode())


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def __init__(self, path, assistant, log_path=None):
        pathlib.Path(path).unlink(missing_ok=True)
        old = os.umask(0o177)
        try:
            super().__init__(str(path), Handler)
        finally:
            os.umask(old)
        self.assistant, self.log_path = assistant, log_path
        self.tasks = Tasks(str(path))

    def log(self, r, mode, seconds):
        line = {"time": now(), "route": r.name, "decided_by": r.by, "mode": mode, "seconds": round(seconds, 3)}
        print(f"  route={r.name} ({r.by}) mode={mode} {seconds:.2f}s", file=sys.stderr, flush=True)
        if self.log_path:
            with open(self.log_path, "a") as f:
                f.write(json.dumps(line) + "\n")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--socket", required=True)
    ap.add_argument("--docketd", required=True)
    ap.add_argument("--mode", choices=["private", "connected", "hybrid"], default=CONFIG["network"]["mode"])
    ap.add_argument("--log")
    ap.add_argument("--scrub-log", action="append", default=[], help="a log holding answer text; emptied when a document is removed")
    ap.add_argument("--keep-warm", type=int, default=0, metavar="MINUTES", help="keep the local model resident (empty requests only; 0 = off)")
    ap.add_argument("--conversations", help="directory for stored conversations (none: nothing is stored)")
    args = ap.parse_args()
    print(f"{CONFIG['identity']['name']} gateway, {args.mode} mode, on {args.socket}", file=sys.stderr, flush=True)
    if args.keep_warm > 0:
        from .common import keep_warm
        keep_warm(args.keep_warm, threading.Event())
    assistant = Assistant(args.docketd, args.mode, store=Store(args.conversations) if args.conversations else None)
    assistant.scrub_logs = args.scrub_log
    assistant.finish_removal()
    Server(args.socket, assistant, args.log).serve_forever()
