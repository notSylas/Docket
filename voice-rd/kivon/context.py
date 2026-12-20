"""The conversation's working state, built only from evidence the document engine returned and from what the USER said.

What it keeps (bounded, per conversation): the table rows the engine cited (their column names and row keys, never an
assistant sentence), the recent analytical operations (a lookup of one measure for one row, or a difference between rows),
and the suggestions on offer. From that it turns a follow-up that depends on context into an explicit question:

    "what is the difference between these two months?"  -> "What is the difference between March and April revenue?"
    "let's look at expenses instead"                     -> "What is the difference between March and April costs?"
    "do the same for May" / "which one was higher?" / "how much did it grow?" / "what else should we analyze?"

The explicit question then goes through the normal engine, which rebuilds every figure from the original evidence and checks
scope, source version, units and ambiguity itself. Nothing numeric is carried over here. Column names and row keys are read
from the cited rows, so this works for any sheet, not only the one in an example. If the context does not settle the meaning,
the answer is one short clarifying question, not a guess.
"""
from __future__ import annotations
import re
from collections import OrderedDict

from .insights import observations, parse_values, recommendation, wants
from .relevance import content, keeps, only_answers, same, words as _tokens

MONTHS = ("january february march april may june july august september october november december "
          "jan feb mar apr jun jul aug sep sept oct nov dec").split()
_MONTH_RE = r"(?:%s)" % "|".join(MONTHS)
# Words that name a column of the sheet only loosely. A mapping is always reported to the user, never silent.
SYNONYMS = {"expense": "cost", "expenses": "cost", "spending": "cost", "spend": "cost", "expenditure": "cost", "expenditures": "cost",
            "outgoings": "cost", "overheads": "cost", "income": "revenue", "takings": "revenue", "turnover": "revenue", "sales": "revenue"}
MAX_ROWS, MAX_OPS = 40, 8
_COSTLIKE = {"cost", "expense", "spend", "spending", "expenditure", "overhead", "outgoing", "loss"}

_KV = re.compile(r"^\s*([^:\n|]+?)\s*:\s*(.+?)\s*$")
_NUM = re.compile(r"^-?[\d,]+(?:\.\d+)?%?$")
_YES = re.compile(r"^\s*(?:yes|yeah|yep|yup|sure|ok|okay|please|go ahead|do it|go on|why not|sounds good|that would be great|let'?s do (?:it|that))\b", re.I)
_NO = re.compile(r"^\s*(?:no|nope|nah|not now|not really|skip (?:it|that)|no thanks|no thank you|maybe later|never mind|don'?t)\b", re.I)
_ORDINAL = {"first": 0, "1st": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2, "last": -1}
_COMPARE = re.compile(r"\b(?:difference|differ(?:s|ent|ence)?|compare[sd]?|comparison|versus|vs\.?|higher|lower|bigger|smaller|larger|greater|"
                      r"increase[ds]?|decrease[ds]?|grew|grow(?:th|n)?|rose|rise|fell|fall|drop(?:ped)?|change[ds]?|gap|"
                      r"how much (?:more|less|higher|lower|bigger|smaller|larger))\b", re.I)
_PERCENT = re.compile(r"\b(?:percent(?:age)?|per cent|growth rate|rate of (?:growth|change)|how fast)\b|%", re.I)
_REFERS = re.compile(r"\b(?:them|those|these|both|the two|two (?:months|periods|values|figures|numbers)|previous (?:two|ones?)|last two|that|it|the other)\b", re.I)
_QUESTIONY = re.compile(r"^\s*(?:(?:and|so|okay|now)\s+)*(?:what|which|how|is|was|were|are|did|do|does|can|could|tell|give|show|compare)\b", re.I)
_WANTS_IDEAS = re.compile(
    r"\b(?:what\s+(?:else|more)\b.*\b(?:analy[sz]e|look(?:\s+at)?|check|compare|examine|explore|useful|worth|interesting|helpful)|"
    r"what\s+(?:should|could|can|shall)\s+(?:we|i)\s+(?:look at|analy[sz]e|check|compare|do|examine|explore|try)(?:\s+(?:next|now|else))?|"
    r"what\s+(?:am i|are we)\s+missing|(?:is there )?anything\s+(?:else\s+)?(?:important|interesting|worth|useful|notable)|"
    r"what\s+(?:else\s+)?(?:is|would be)\s+(?:worth|useful|interesting)|"
    r"what\s+else\s+(?:should|could|can|do)\s+(?:we|i)\s+(?:investigate|know|review|read|ask|look into|be aware of|need to know)|is there anything (?:i|we) should (?:know|be aware of)|"
    r"what\s+next|where\s+(?:should|do)\s+(?:we|i)\s+(?:go|start|look)\s*(?:next|from here)?|"
    r"suggest\s+(?:something|anything|what)|any\s+(?:suggestions|ideas|recommendations)|help me understand (?:this|it|that)(?: better)?)", re.I)

_RETURN = re.compile(r"^(?:(?:and|so|okay|now)\s+)*(?:let'?s |can we |could we |i want to |i'd like to )?(?:go back|get back|return|switch back|come back)(?: to)?\s+(?:the |our |that |my )?(?P<x>.+?)[.?!]*$", re.I)
_CONTINUE = re.compile(r"^(?:(?:and|so|okay|now)\s+)*(?:let'?s |can we |could we )?(?:continue|carry on|pick up|resume)\b(?: where we left off| from before| from earlier| with that)?[.?!]*$", re.I)
_SOMETHING_ELSE = re.compile(r"^(?:(?:and|so|okay|now)\s+)*(?:let'?s |can we |could we |let me )?(?:(?:talk|discuss|ask|look at|move on to)\s+something (?:else|different)|change (?:the )?(?:subject|topic)|(?:start )?(?:a )?new topic)[.?!]*$", re.I)
_LEAD = r"^(?:(?:and|so|okay|now)\s+)*(?:actually[,.]?\s+)?"
_SWITCH_PATTERNS = [
    re.compile(_LEAD + r"(?:what|how)\s+about\s+(?:the\s+)?(?P<x>.+)$", re.I),
    re.compile(_LEAD + r"(?:let'?s|let us|can we|could we|shall we|i want to|i'd like to|i would like to|please|now)?\s*"
               r"(?:look at|have a look at|see|check|try|use|switch to|move on to|move to|go to|talk about|focus on|examine|analy[sz]e|do|compare|show(?: me)?|tell me about)\s+"
               r"(?:the\s+)?(?P<x>.+)$", re.I),
    re.compile(_LEAD + r"(?P<x>.+?)\s+instead\b.*$", re.I),
    re.compile(_LEAD + r"(?:the\s+)?same\s+(?:for|with|thing for|but for)\s+(?:the\s+)?(?P<x>.+)$", re.I),
    re.compile(_LEAD + r"(?:do|repeat)\s+(?:the\s+)?same\s+(?:thing\s+)?(?:for|with)\s+(?:the\s+)?(?P<x>.+)$", re.I),
    re.compile(r"^(?:and|also|now)\s+(?:the\s+)?(?P<x>.+)$", re.I),
]


def _plain(name: str) -> tuple[str, str]:
    m = re.match(r"^(.*?)\s*\((.*?)\)\s*$", name)
    return ((m[1].strip(), m[2].strip()) if m else (name.strip(), ""))


def parse_row(excerpt: str) -> dict | None:
    """A cited spreadsheet row: its key (the first non-numeric field, e.g. Month: March) and its numeric columns."""
    key, cols, sheet = None, OrderedDict(), None
    for line in re.split(r"\n|\s\|\s", excerpt or ""):
        m = _KV.match(line)
        if not m:
            continue
        name, val = m[1].strip(), m[2].strip()
        low = name.lower()
        if low == "sheet":
            sheet = val
            continue
        if low == "row":
            continue
        if _NUM.match(val):
            plain, unit = _plain(name)
            cols[plain] = unit
        elif key is None:
            key = (name, val)
    if key is None or not cols:
        return None
    return {"key_field": key[0], "key_value": key[1], "columns": cols, "sheet": sheet}


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def _stem(w: str) -> str:
    return w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w


def match_measure(text: str, columns: list[str]) -> tuple[str, str | None] | None:
    """The column a phrase refers to: (column, the loose word used when it is only a synonym of the column) or None."""
    toks = {_stem(w) for w in _words(text)}
    for col in columns:
        parts = [_stem(w) for w in _words(col)]
        if parts and all(p in toks for p in parts):
            return col, None
    for said in _words(text):
        target = SYNONYMS.get(said) or SYNONYMS.get(_stem(said))
        if target:
            for col in columns:
                if _stem(target) in [_stem(w) for w in _words(col)]:
                    return col, said
    return None


def _month_list(text: str) -> list[str]:
    return [m.capitalize() for m in re.findall(rf"\b({_MONTH_RE})\b", text, re.I)]


def _join(parts: list[str]) -> str:
    if len(parts) == 1:
        return parts[0]
    if len(parts) == 2:
        return f"{parts[0]} and {parts[1]}"
    return ", ".join(parts[:-1]) + f", and {parts[-1]}"


def _pretty(name: str) -> str:
    base = name.rsplit(".", 1)[0].replace("-", " ").replace("_", " ")
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    kind = {"xlsx": "spreadsheet", "xls": "spreadsheet", "csv": "spreadsheet"}.get(ext, "")
    base = re.sub(r"\s*20\d\d\s*$", "", base).strip()
    return f"the {base} {kind}".strip() if kind and kind not in base.lower() else f"the {base}"


_OPERAND = re.compile(r"^- (?P<measure>.+?) where (?P<field>.+?) is (?P<key>.+?):\s*(?P<value>-?[\d,]+(?:\.\d+)?)(?P<unit>[^\n]*)", re.M)
_DIFF = re.compile(r"^Difference[^:\n]*:\s*(?P<value>-?[\d,]+(?:\.\d+)?)(?P<unit>[^\n]*)", re.M)


def percent_line(answer: str, keys: list[str]) -> str | None:
    """The percentage change between the two rows of a verified difference answer, computed here from the answer's own two
    cited values with exact decimal arithmetic. None unless the answer has exactly those two rows and the first is not zero."""
    from decimal import Decimal, InvalidOperation
    found = list(_OPERAND.finditer(answer or ""))
    ops = {m["key"].strip().lower(): m["value"].replace(",", "") for m in found}
    try:
        a, b = (Decimal(ops[k.lower()]) for k in keys)
    except (KeyError, InvalidOperation, ValueError):
        return None
    if len(keys) != 2 or a == 0 or len(ops) != 2 or len(found) != 2:
        return None
    # both operands must be the same measure in the same unit, and the engine's own difference must follow from them
    if len({(m["measure"].strip().lower(), re.sub(r"\[[^\]]*\]", "", m["unit"]).strip().upper()) for m in found}) != 1:
        return None
    d = _DIFF.search(answer or "")
    if d:
        try:
            first, second = (Decimal(m["value"].replace(",", "")) for m in found)
            if Decimal(d["value"].replace(",", "")) != first - second:
                return None
        except InvalidOperation:
            return None
    pct = ((b - a) / abs(a) * 100).quantize(Decimal("0.1"))
    sign = "+" if pct > 0 else ("-" if pct < 0 else "")
    return f"Percentage change from {keys[0]} to {keys[1]}: {sign}{abs(pct)}% ({a} to {b}), computed from the two cited values."


def edited_answer(answer: str, note: str | None, derive: dict | None, abstained: bool) -> str:
    """The engine's answer with the context note in front and any derived line after it (never on an abstention)."""
    if abstained:
        return answer
    out = answer
    if derive and derive.get("percent"):
        line = percent_line(answer, derive["percent"])
        if line:
            head, sep, tail = out.partition("\nComputed by")
            out = head + "\n" + line + (sep + tail if sep else "")
        else:
            out += "\nA percentage change could not be worked out from those two values."
    return f"{note}\n\n{out}" if note else out


# ---- prose documents (agreements, policies, reports, manuals) --------------------------------------------------------------
_STOP = set("what which who whom whose when where why how is are was were do does did can could would should will shall the a an of in on at to for "
            "and or about under within with from tell me explain say says state states mention mentions regarding according this that these those "
            "there their it its any all my our your please i we you they".split())
_EXCEPTIONS = re.compile(r"\b(?:any |are there |is there )?(?:exceptions?|exclusions?|carve[- ]?outs?|exemptions?|caveats?|unless|special cases?)\b", re.I)
_WHO = re.compile(r"\b(?:apply|applies|applicable)\s+to\s+(?:everyone|everybody|all|both|each|every|the other)|\bwho\s+(?:does|is)\s+(?:that|this|it)\b.*\b(?:apply|cover|bound)|\bboth parties\b|\bapply to everyone\b", re.I)
_IF = re.compile(r"^(?:and\s+|so\s+|okay\s+)*what\s+(?:happens|would happen|if)\s+(?:if\s+)?(?P<x>.+?)[.?!]*$", re.I)
_COMPARE_DOC = re.compile(r"\bcompare\s+(?:that|this|it|them)?\s*(?:clause|section|term|one)?\s*(?:with|to|against|and)\s+(?:the\s+)?(?P<x>(?:other|another|second|previous|first)\b.*?|.+?)[.?!]*$", re.I)
_EXPLAIN = re.compile(r"\b(?:explain|clarify|elaborate on|what does that mean|tell me more|say more|more detail)\b.*", re.I)
_MIGHT = (  # pattern in the retrieved passage -> a question worth asking about that document
    (r"terminat|cancel", "What are the termination conditions in {doc}?"),
    (r"\bnotice\b", "What is the notice period in {doc}?"),
    (r"\bpay(?:ment|able)?\b|invoice|\bfees?\b|due date", "What are the payment terms in {doc}?"),
    (r"renew|auto-?renew|\bterm of\b", "How does {doc} handle renewal or its term?"),
    (r"liab|indemn|damages", "What does {doc} say about liability?"),
    (r"confiden|non-?disclosure", "What are the confidentiality obligations in {doc}?"),
    (r"governing law|jurisdiction|arbitrat|dispute", "How are disputes handled in {doc}?"),
    (r"\bwithin\s+\d+\s+(?:business\s+)?days|\bby\s+\w+\s+\d{1,2}\b|\bdeadline", "Which deadlines or time limits does {doc} set?"),
)


def topic_of(question: str) -> str:
    """The subject of a prose question in the user's own words ("What are the payment terms in the supplier agreement?" -> "payment terms")."""
    q = re.sub(r"\b(?:in|of|under|within|from)\s+(?:the\s+)?[\w\- .]*?\b(?:agreement|contract|policy|handbook|report|manual|document|file|memo|note|addendum|guide)\b.*$", "", question, flags=re.I)
    asking = {"okay", "ok", "so", "now", "please", "give", "brief", "quick", "short", "overview", "summary", "summarise", "summarize", "describe",
              "me", "us", "can", "could", "would", "know", "detail", "details", "again", "about", "list", "show"}
    words = [w for w in re.findall(r"[A-Za-z][\w'-]*", q) if w.lower() not in _STOP and w.lower() not in asking]
    return " ".join(words[:5]).lower()


def _doc_label(name: str) -> str:
    return re.sub(r"\.\w{2,5}$", "", name).replace("-", " ").replace("_", " ").strip()


class Working:
    def __init__(self):
        self.rows: OrderedDict = OrderedDict()     # (source, key_field, key_value) -> columns, from cited rows only
        self.ops: list[dict] = []                  # recent operations, newest last
        self.sources: OrderedDict = OrderedDict()  # documents this conversation has drawn evidence from
        self.pending: list[dict] = []              # suggestions on offer: {"label", "ask", "words", "source"}
        self.offered: set[str] = set()
        self.declined: set[str] = set()
        self.clarify: dict | None = None
        self.topic: str | None = None
        self.sections: list[dict] = []             # prose passages discussed: {"source", "topic", "q"} (no passage text is saved)
        self._snips: OrderedDict = OrderedDict()   # source -> retrieved passages, in memory only, never saved with a conversation
        self.recent: str = ""                      # "table" or "prose": which kind of evidence the last answer rested on
        self.values: OrderedDict = OrderedDict()   # figures of cited rows, in memory only: never saved, never restored

    # ---- what the engine's evidence taught us -------------------------------------------------------------
    def observe(self, question: str, abstained: bool, citations: list[dict]) -> None:
        keys, source = [], None
        for c in citations or []:
            name = c.get("source_display_name") or ""
            if name:
                self.sources[name] = "cited"
                self.sources.move_to_end(name)
                self.topic = name
            row = parse_row(c.get("excerpt", ""))
            if not row and name and not abstained and len((c.get("excerpt") or "").split()) >= 6:
                self._prose_seen(question, name, c["excerpt"])
            if not row or not name:
                continue
            self.recent = "table"
            ident = (name, row["key_field"], row["key_value"])
            self.rows[ident] = row["columns"]
            self.rows.move_to_end(ident)
            if not abstained:
                self.values[ident] = parse_values(c.get("excerpt", ""), row["columns"])
            keys.append(row["key_value"])
            source = (name, row["key_field"])
        while len(self.rows) > MAX_ROWS:
            self.values.pop(self.rows.popitem(last=False)[0], None)
        if abstained or not keys or not source:
            return
        found = match_measure(question, self.columns(source[0]))
        measure = found[0] if found else None
        last = self.ops[-1] if self.ops else None
        if measure is None and last and last["source"] == source[0]:
            measure = last["measure"]              # "and April?" keeps the measure of the question before it
        if measure is None:
            return
        keys = list(dict.fromkeys(keys))
        ql = question.lower()
        pos = {k: (ql.find(k.lower()) if k.lower() in ql else 10**6 + i) for i, k in enumerate(keys)}
        keys.sort(key=lambda k: pos[k])
        kind = "difference" if len(keys) >= 2 else "lookup"
        self.ops.append({"kind": kind, "measure": measure, "keys": keys[:2] if kind == "difference" else keys[:1],
                         "source": source[0], "key_field": source[1], "question": question})
        self.ops = self.ops[-MAX_OPS:]
        self.pending = []                          # a new answer makes the old offers stale

    def _prose_seen(self, question: str, name: str, excerpt: str) -> None:
        topic = topic_of(question)
        if topic and not any(x["source"] == name and x["topic"] == topic for x in self.sections):
            self.sections.append({"source": name, "topic": topic, "q": question})
            self.sections = self.sections[-12:]
        self._snips.setdefault(name, [])
        self._snips[name] = (self._snips[name] + [excerpt[:700]])[-6:]
        self._snips.move_to_end(name)
        while len(self._snips) > 6:
            self._snips.popitem(last=False)
        self.recent = "prose"

    def columns(self, source: str) -> list[str]:
        out: list[str] = []
        for (s, _, _), cols in self.rows.items():
            if s == source:
                out += [c for c in cols if c not in out]
        return out

    def revalidate(self, names: list[str] | None) -> None:
        """Evidence that is no longer in the library (deleted, revoked) cannot be recovered from this state."""
        if names is None:
            return
        live = set(names)
        for k in [k for k in self.rows if k[0] not in live]:
            del self.rows[k]
            self.values.pop(k, None)
        self.ops = [o for o in self.ops if o["source"] in live]
        self.sections = [x for x in self.sections if x["source"] in live]
        for k in [k for k in self._snips if k not in live]:
            del self._snips[k]
        self.sources = OrderedDict((n, v) for n, v in self.sources.items() if n in live)
        if self.topic not in live:
            self.topic = None
        self.pending = [p for p in self.pending if p.get("source") in (None, *live)]

    def forget(self) -> None:
        self.__init__()

    # Saved with a conversation: column names and row keys only; no figure is ever stored here.
    def to_dict(self) -> dict:
        return {"rows": [[list(k), list(v.items())] for k, v in self.rows.items()], "ops": self.ops, "sources": list(self.sources),
                "offered": sorted(self.offered), "declined": sorted(self.declined), "topic": self.topic,
                "sections": self.sections, "recent": self.recent}

    @classmethod
    def from_dict(cls, d: dict | None) -> "Working":
        w = cls()
        try:
            for k, items in (d or {}).get("rows", []):
                w.rows[tuple(k)] = OrderedDict((a, b) for a, b in items)
            w.ops = [o for o in (d or {}).get("ops", []) if {"kind", "measure", "keys", "source", "key_field"} <= set(o)][-MAX_OPS:]
            w.sources = OrderedDict((n, "cited") for n in (d or {}).get("sources", []))
            w.offered, w.declined = set((d or {}).get("offered", [])), set((d or {}).get("declined", []))
            w.topic = (d or {}).get("topic")
            w.sections = [x for x in (d or {}).get("sections", []) if {"source", "topic", "q"} <= set(x)][-12:]
            w.recent = (d or {}).get("recent", "") if (d or {}).get("recent") in ("table", "prose") else ""
        except (TypeError, ValueError):
            return cls()
        return w

    # ---- what the user asks now -------------------------------------------------------------------------------
    def resolve(self, question: str, names: list[str] | None = None) -> dict | None:
        """None: not a context-dependent turn, leave it to the router. Otherwise {"ask" | "say", "note"?}.
        A request built from context is used only if it still says everything the user said (kivon/relevance.py)."""
        self.revalidate(names)
        offers = self.pending
        got = self._resolve(question, names)
        if got and "ask" in got and not got.pop("chosen", False) and not keeps(question, got["ask"]):
            got = None
        if got is None and self.pending is offers:
            self.pending = []                      # the user moved on: an old offer must not answer a later sentence
        return got

    def _resolve(self, question: str, names: list[str] | None = None) -> dict | None:
        q = " ".join(question.strip().split())
        low = q.lower()
        if self.clarify:
            got = self._answer_clarification(low)
            if got is not None:
                return got
        if self.pending:
            got = self._answer_offer(low)
            if got is not None:
                return got
        topic = self._topic(q, low)
        if topic is not None:
            return topic
        kind = wants(low)
        if kind == "observe":
            return self.observe_aloud(names or [])
        if kind == "recommend":
            return self.recommend(names or [])
        # A request for ideas is only that when it names no subject of its own ("... before signing this agreement" does).
        if _WANTS_IDEAS.search(low) and not self._own_subject(low):
            return self.ideas(names or [])
        if self.sections and (self.recent == "prose" or not self.ops):
            got = self._prose(q, low, names or [])
            if got is not None:
                return got
        op = self.ops[-1] if self.ops else None
        if op is None:
            return None
        if len(set(m.lower() for m in _month_list(low))) >= 2:
            return None                            # the user named both rows; the engine answers as asked
        return self._switch(q, op) or self._compare(q, low, op)

    def _own_subject(self, low: str) -> list[str]:
        """Words of a request for ideas that are about something in particular."""
        general = set("else analyze analyse analysis investigate check examine explore look next should could worth useful interesting helpful "
                      "important notable missing suggest suggestion suggestions idea ideas recommendation recommendations thing things anything "
                      "something know read ask review aware basis based discuss discussed until now far we've conversation anyway from here "
                      "where start understand better data sheet spreadsheet until think looking going here".split())
        return [w for w in content(low) if w not in general and w.rstrip("s") not in general]

    def observe_aloud(self, names: list[str]) -> dict:
        got = observations(self.rows, self.values)
        if got:
            self.pending = []
            return {"say": got}
        if self.sources:
            name = next(reversed(self.sources))
            columns = self.columns(name)
            if columns:
                ask = f"List the {' and '.join(c.lower() for c in columns[:3])} for every row in {name}."
                self.pending = [{"label": "read the whole table", "ask": ask, "words": ["read", "table", "rows"], "source": name}]
                return {"say": f"I don't have enough of {_pretty(name)} in front of me to say what stands out. Shall I read all of its rows first?"}
            return self.ideas(names)
        return self.recommend(names)

    def recommend(self, names: list[str]) -> dict:
        pick, say = recommendation(names, list(self.sources), [x["topic"] for x in self.sections], [o["measure"] for o in self.ops])
        self.pending = [{"label": _pretty(pick), "ask": f"What does {pick} cover?", "words": _words(_pretty(pick))[1:], "source": pick}] if pick else []
        return {"say": say}

    def drop_last(self) -> bool:
        """"Forget that calculation": the latest operation no longer counts as context. Evidence rows stay (they hold no figures)."""
        if not self.ops:
            return False
        self.ops.pop()
        self.pending = []
        return True

    def _describe(self, op: dict) -> str:
        what = f"{op['measure'].lower()} for {_join(op['keys'])}"
        return f"{what} in {_pretty(op['source'])}"

    def _prose(self, q: str, low: str, names: list[str]) -> dict | None:
        """Follow-ups about the passage under discussion become explicit questions about that document, answered by the engine from the
        documents. Nothing here states what a document says; a clause the user returns to is asked again, not recalled."""
        cur = self.sections[-1]
        doc, topic = cur["source"], cur["topic"]
        if len(low.split()) > 22:
            return None
        m = _RETURN.match(q)
        if m:                                                           # "go back to the payment terms"
            want = {_stem(w) for w in _words(m["x"])} - _STOP - {"earlier", "previous", "one", "section", "clause", "part", "discussion"}
            for sec in reversed(self.sections):
                if want and want <= {_stem(w) for w in _words(sec["topic"])}:
                    self.sections.append(self.sections.pop(self.sections.index(sec)))
                    return {"ask": sec["q"], "note": f"Back to {sec['topic']} in {_doc_label(sec['source'])}."}
            return None
        m = _COMPARE_DOC.search(q)
        if m and re.search(r"\bcompare\b", low):                       # "compare that with the other agreement"
            others = [n for n in names if n != doc and n not in (x for x in ())]
            kind = re.search(r"\b(agreement|contract|policy|handbook|report|manual|memo|addendum|guide)\b", low) or re.search(r"\b(agreement|contract|policy|handbook|report|manual)\b", doc.lower())
            if kind:
                others = [n for n in others if kind[1].lower() in n.lower()] or others
            named = [n for n in others if _doc_label(n).lower() in low or any(len(w) > 3 and w in low for w in _words(_doc_label(n)))]
            others = named or others
            if len(others) == 1:
                return {"ask": f"Compare {topic} in {doc} with {topic} in {others[0]}.", "note": None}
            if not others:
                return {"say": "I don't see another document to compare it with."}
            return {"say": f"Which document should I compare {topic} with: {_join([_doc_label(n) for n in others[:4]])}?"}
        if _EXCEPTIONS.search(low) and not _IF.match(q):
            return {"ask": f"Are there any exceptions to {topic} in {doc}?"}
        if _WHO.search(low):
            return {"ask": f"Who does {topic} in {doc} apply to?"}
        m = _IF.match(q)
        if m and re.search(r"\b(?:we|i|you|they|one|a party|either|someone|terminat|cancel|miss|late|break|breach|default|fail)", m["x"], re.I):
            irregular = {"have": "has", "do": "does", "are": "is", "am": "is", "were": "was", "can": "can", "will": "will", "cannot": "cannot", "can't": "can't"}
            what = re.sub(r"\b(?:we|i)\s+(\w+)", lambda g: "a party " + irregular.get(g[1].lower(), g[1] + ("es" if g[1].endswith(("s", "sh", "ch", "x")) else "s")), m["x"], flags=re.I)
            what = re.sub(r"\b(?:we|i)\b", "a party", what, flags=re.I)
            return {"ask": f"What does {doc} say about what happens if {what}?"}
        if _EXPLAIN.search(low) and not _WANTS_IDEAS.search(low):
            return {"ask": f"Explain {topic} in {doc} in plain language."}
        return None

    def prose_ideas(self, names: list[str]) -> dict | None:
        """Suggestions for a prose document, each tied to words that appear in the passages retrieved for it. Missing evidence is named as such."""
        doc = self.sections[-1]["source"]
        text = " ".join(self._snips.get(doc, [])).lower()
        covered = " ".join(x["topic"] + " " + x["q"] for x in self.sections if x["source"] == doc).lower()
        asked = {x["q"] for x in self.sections} | self.offered | self.declined
        options = []
        for pat, tmpl in _MIGHT:
            ask = tmpl.format(doc=doc)
            label = tmpl.format(doc="the " + _doc_label(doc))
            if re.search(pat, text) and ask not in asked and not re.search(pat, covered):
                options.append({"label": label[0].lower() + label[1:].rstrip("?."), "ask": ask, "words": [w for w in _words(pat.replace("\\b", " ")) if len(w) > 4][:2] or [pat[:6]],
                                "source": doc})
        options = options[:3]
        seen = _join(list(dict.fromkeys(x["topic"] for x in self.sections if x["source"] == doc))[-3:])
        if options:
            self.pending = options
            self.offered |= {o["ask"] for o in options}
            return {"say": f"In the {_doc_label(doc)} we've covered {seen}. The passages I pulled up also mention things you could ask about, such as "
                           f"{_join([o['label'] for o in options])}. This is only from those passages, not the whole document. Which would you like?"}
        return {"say": f"We've covered {seen} in the {_doc_label(doc)}. Nothing else in the passages I retrieved stands out, "
                       "and I can't tell what the rest of the document says without asking. Tell me what you're trying to find out and I'll look."}

    def _topic(self, q: str, low: str) -> dict | None:
        """Going back, carrying on, or leaving the subject. Only the working state moves; nothing is computed."""
        if _SOMETHING_ELSE.match(q):
            self.ops, self.pending, self.clarify = [], [], None      # an unrelated topic inherits nothing
            return {"say": "Sure. What would you like to talk about?"}
        if _CONTINUE.match(q):
            if self.ops:
                return {"say": f"We were looking at {self._describe(self.ops[-1])}."}
            if self.sources:
                return {"say": f"We were last on {_pretty(next(reversed(self.sources)))}."}
            return {"say": "We haven't looked at anything yet."}
        m = _RETURN.match(q)
        if not m:
            return None
        want = {_stem(w) for w in _words(m["x"])} - {"the", "earlier", "previous", "analysis", "discussion", "topic", "conversation", "one", "to"}
        if not want:
            return None
        for i in range(len(self.ops) - 1, -1, -1):                   # "back to the revenue analysis"
            o = self.ops[i]
            if want & {_stem(w) for w in _words(o["measure"])}:
                self.ops.append(self.ops.pop(i))
                self.topic = o["source"]
                return {"say": f"Back to {self._describe(o)}. Go ahead."}
        for name in reversed(list(self.sources)):                    # "back to the agreement"
            if want & {_stem(w) for w in _words(name.rsplit(".", 1)[0].replace("-", " ").replace("_", " "))}:
                self.topic = name
                for i in range(len(self.ops) - 1, -1, -1):
                    if self.ops[i]["source"] == name:
                        self.ops.append(self.ops.pop(i))
                        break
                return {"say": f"Back to {_pretty(name)}. What would you like to know?"}
        return None

    def _ask_for(self, kind: str, measure: str, keys: list[str], op: dict) -> str:
        field = op["key_field"].lower()
        joiner = "in" if field in ("month", "period", "year", "quarter", "date") else "for"
        if kind == "difference":
            return f"What is the difference in {measure.lower()} between {keys[0]} and {keys[1]}?"
        if kind == "percent":
            return f"What is the percentage change in {measure.lower()} from {keys[0]} to {keys[1]}?"
        verb = "were" if measure.lower().endswith("s") and not measure.lower().endswith("ss") else "was"
        return f"What {verb} the {measure.lower()} {joiner} {keys[0]}?"

    def _pair(self, op: dict) -> list[str] | None:
        """The two rows a comparison refers to: the last difference, or the last two lookups of one measure in one source."""
        if op["kind"] == "difference":
            return list(op["keys"])
        recent = [o for o in self.ops if o["source"] == op["source"] and o["measure"] == op["measure"] and o["kind"] == "lookup"]
        keys = list(dict.fromkeys(o["keys"][0] for o in recent))
        return keys[-2:] if len(keys) >= 2 else None

    def _compare(self, q: str, low: str, op: dict) -> dict | None:
        if not _COMPARE.search(low) or len(low.split()) > 18:
            return None
        named = list(dict.fromkeys(_month_list(low)))
        if not (_REFERS.search(low) or named or _QUESTIONY.match(q)):
            return None
        if len(named) == 1:                        # "how does that compare to May?"
            base = op["keys"][-1]
            if base.lower() == named[0].lower():
                return None
            keys = [base, named[0]]
        else:
            keys = self._pair(op)
            if keys is None:
                recent = list(dict.fromkeys(k for o in self.ops for k in o["keys"]))
                if len(recent) >= 3 and _REFERS.search(low):
                    self.clarify = {"kind": "pick", "options": recent[-3:], "measure": op["measure"], "op": op}
                    return {"say": f"Which two should I compare: {_join(recent[-3:])}? Name the two."}
                return None
        named_measure = match_measure(low, self.columns(op["source"]))
        measure = named_measure[0] if named_measure else op["measure"]      # "...in revenue" beats the measure last discussed
        if _PERCENT.search(low):
            return {"ask": self._ask_for("difference", measure, keys, op), "derive": {"percent": keys}}
        return {"ask": self._ask_for("difference", measure, keys, op)}

    def _switch(self, q: str, op: dict) -> dict | None:
        text = q.rstrip(" .?!")
        x = None
        for pat in _SWITCH_PATTERNS:
            m = pat.match(text)
            if m:
                x = m["x"].strip()
                break
        if not x or len(x.split()) > 9:
            return None
        found = match_measure(x, self.columns(op["source"]))
        months = list(dict.fromkeys(_month_list(x)))
        if found and found[0] != op["measure"] and not months:
            column, loose = found
            note = None
            if loose:
                note = (f"I found a {column} column, not {loose}, so I'm using {column}. "
                        f"They may not mean exactly the same thing.")
            kind = "difference" if op["kind"] == "difference" else "lookup"
            return {"ask": self._ask_for(kind, column, list(op["keys"]), op), "note": note}
        if months and not found:
            if op["kind"] == "lookup":
                return {"ask": self._ask_for("lookup", op["measure"], months[:1], op)}
            self.clarify = {"kind": "newkey", "new": months[0], "op": op}
            return {"say": f"Do you want {months[0]} on its own, or compared with {op['keys'][-1]}?"}
        return None

    def _answer_clarification(self, low: str) -> dict | None:
        c, self.clarify = self.clarify, None
        op = c["op"]
        if c["kind"] == "newkey":
            if re.search(r"\b(?:compare[d]?|with|against|versus|difference)\b", low):
                return {"ask": self._ask_for("difference", op["measure"], [op["keys"][-1], c["new"]], op)}
            if re.search(r"\b(?:own|alone|just|only|separate(?:ly)?|by itself)\b", low):
                return {"ask": self._ask_for("lookup", op["measure"], [c["new"]], op)}
        elif c["kind"] == "pick":
            picked = list(dict.fromkeys(m for m in _month_list(low) if m in c["options"]))
            if len(picked) == 2:
                return {"ask": self._ask_for("difference", c["measure"], picked, op)}
        return None

    # ---- suggestions -------------------------------------------------------------------------------------------
    def ideas(self, names: list[str]) -> dict:
        """What would be worth looking at next, from this conversation's evidence only. It computes nothing."""
        if self.sections and (self.recent == "prose" or not self.ops):
            got = self.prose_ideas(names)
            if got:
                return got
        op = self.ops[-1] if self.ops else None
        if op:
            cols = self.columns(op["source"])
            keys = self._pair(op) or list(op["keys"])
            others = [c for c in cols if c != op["measure"]]
            m = op["measure"].lower()
            tail = _join(keys)
            options: list[dict] = []
            if len(keys) == 2:
                options.append({"label": f"how {m} changed from {keys[0]} to {keys[1]}, as a percentage",
                                "ask": self._ask_for("difference", op["measure"], keys, op), "derive": {"percent": keys},
                                "words": ["percent", "percentage", "growth"]})
            for c in others[:2]:
                kind = "difference" if len(keys) == 2 else "lookup"
                options.append({"label": f"{c.lower()} for {tail}", "ask": self._ask_for(kind, c, keys, op), "words": [c.lower()]})
            costs = [c for c in cols if _stem(_words(c)[0]) in _COSTLIKE] if cols else []
            gains = [c for c in cols if c not in costs]
            if costs and gains:
                main = op["measure"] if op["measure"] in gains else gains[0]
                options.append({"label": f"{main.lower()} less the recorded {costs[0].lower()}", "caveat": True,
                                "ask": f"What is {main.lower()} minus {costs[0].lower()} in {tail}?",
                                "words": ["less", "minus", "net", "after", "remaining"]})
            options = [o for o in options if o["ask"] not in self.declined and o.get("ask")]
            options = ([o for o in options if o["ask"] not in self.offered] or options)[:3]
            if options:
                self.pending = [o | {"source": op["source"]} for o in options]
                self.offered |= {o["ask"] for o in options}
                text = f"From what we've looked at in {_pretty(op['source'])}, I could show {_join([o['label'] for o in options])}."
                if any(o.get("caveat") for o in options):
                    text += " The last is only revenue minus the costs recorded; I wouldn't call it profit without more context."
                return {"say": text + " Which would you like?"}
        unseen = [n for n in names if n not in self.sources]
        if self.sources and unseen:
            pick = unseen[:3]
            self.pending = [{"label": _pretty(n), "ask": f"What does {n} cover?", "words": _words(_pretty(n))[1:], "source": n} for n in pick]
            have = _pretty(next(reversed(self.sources)))
            return {"say": f"So far we've only looked at {have}. I haven't opened {_join([_pretty(n) for n in pick])} yet. "
                           f"I could tell you what {'it covers' if len(pick) == 1 else 'any of them covers'}. Which one?"}
        if self.sources:
            return {"say": f"I don't see a specific next step from what we've covered in {_pretty(next(reversed(self.sources)))}. "
                           "Tell me what you're trying to find out and I'll look for it."}
        if names:
            self.pending = [{"label": _pretty(n), "ask": f"What does {n} cover?", "words": _words(_pretty(n))[1:], "source": n} for n in names[:4]]
            return {"say": f"We haven't looked at anything yet. I could start with {_join([_pretty(n) for n in names[:4]])}. Which one?"}
        return {"say": "There's nothing in the library yet, so there's nothing to analyze. Import a document first."}

    def _answer_offer(self, low: str) -> dict | None:
        pend = self.pending
        if _NO.match(low) and len(low.split()) <= 6 and only_answers(low, ["no", "nope", "nah", "not", "really", "now", "skip", "later", "maybe", "never", "mind", "don't", "thank"]):
            self.declined |= {p["ask"] for p in pend}
            self.pending = []
            return {"say": "Okay."}
        pick = None
        offered_words = [w for p in pend for w in [*p.get("words", []), *_tokens(p["label"])]] + list(_ORDINAL)
        if not only_answers(low, offered_words):
            return None                              # the sentence says something of its own: it is not a choice
        toks = set(_words(low))
        for w, i in _ORDINAL.items():
            if w in toks and -len(pend) <= i < len(pend):
                pick = pend[i]
                break
        if pick is None:
            hits = [p for p in pend if any(same(w, t) for w in p.get("words", []) if w for t in toks)]
            if len(hits) == 1:
                pick = hits[0]
        if pick is None and _YES.match(low) and len(low.split()) <= 8:
            pick = pend[0]                         # "yes" after a list means "start with the first"
        if pick is None:
            return None
        self.pending = []
        return {"ask": pick["ask"], "chosen": True} | ({"derive": pick["derive"]} if pick.get("derive") else {})
