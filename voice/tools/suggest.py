"""Bounded conversational initiative. A suggestion is made only when everything it offers is already in the conversation or in
the evidence just cited, and it is an OFFER: nothing runs unless the user says yes, and then the offered question goes through
the normal verified path. Nothing is invented, nothing is computed here, and no suggestion is made when the level is off.

levels: off = never; low = offer a comparison once, when two lookups of one measure sit side by side;
balanced = also offer to compare another figure that the cited rows themselves contain; high = the same, offered every time."""
from __future__ import annotations
import pathlib, re, sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from kivon import followups  # noqa: E402

LEVELS = ("off", "low", "balanced", "high")
_DIFF = re.compile(r"^Difference \(first minus second\):", re.M)
_ROW_VALUE = re.compile(r"^\s*([A-Za-z][\w ()%/&.-]*?):\s*(-?[\d,]+(?:\.\d+)?)\s*$", re.M)
_SKIP = re.compile(r"^(?:row|sheet|month|period|date|year|quarter|id|name)\b", re.I)


def _other_measures(citations: list[dict], measure: str) -> list[str]:
    """Numeric columns that appear in the very rows the answer cited, apart from the one just asked about."""
    seen: list[str] = []
    for c in citations:
        for key, _ in _ROW_VALUE.findall(c.get("excerpt", "")):
            plain = re.sub(r"\s*\(.*?\)", "", key).strip().lower()
            if plain and not _SKIP.match(plain) and measure not in plain and plain not in measure and plain not in seen:
                seen.append(plain)
    return seen


def suggest(level: str, question: str, history_questions: list[str], answer: str, citations: list[dict], offered: list[str]) -> dict | None:
    if level not in LEVELS or level == "off" or not answer:
        return None
    asked = history_questions + [question]
    seen = followups.lookups(asked)
    always = level == "high"
    if _DIFF.search(answer):
        # A difference was just given: offer another figure from those same rows.
        if level in ("balanced", "high"):
            periods = re.findall(r"where \w+ is ([A-Za-z]+(?: (?:19|20)\d\d)?):", answer)
            m = re.search(r"^- (.+?) where ", answer, re.M)
            measure = re.sub(r"\s*\(.*?\)", "", m[1]).strip().lower() if m else ""
            if len(periods) == 2 and measure and (other := _other_measures(citations, measure)):
                offer = f"What is the difference between {periods[0]} and {periods[1]} {other[0]}?"
                if always or offer not in offered:
                    return {"say": f"I can also compare {other[0]} for those months.", "offer": offer}
        return None
    if len(seen) >= 2 and seen[-1] and seen[-2]:
        a, b = seen[-2], seen[-1]
        if a["measure"] == b["measure"] and a["period"] != b["period"] and (a["year"] or "") == (b["year"] or ""):
            offer = f"What is the difference between {a['period']}{' ' + a['year'] if a['year'] else ''} and {b['period']}{' ' + b['year'] if b['year'] else ''} {a['measure']}?"
            if always or offer not in offered:
                return {"say": f"I can also compare it with {a['period']}.", "offer": offer}
    return None
