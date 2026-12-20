"""Spoken references to two earlier lookups ("What is the difference between them?"), made explicit from the USER's own words.

Only the user's previous questions are read, never an assistant answer, and no figure is carried over: the explicit
question goes to the document engine, which rebuilds both values from the original evidence and checks scope, document
versions, units and ambiguity itself. Anything unclear is left exactly as spoken, and the engine then asks.
"""
import re

MONTH = (r"(?:january|february|march|april|may|june|july|august|september|october|november|december|"
         r"jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)")
_LOOKUP = re.compile(
    rf"^\s*(?:and\s+)?(?:what|how much)\s+(?:was|is|were|are)\s+(?:the\s+)?(?P<measure>[a-z][a-z0-9 ()%/&-]*?)\s+"
    rf"(?:in|for|of|during)\s+(?P<period>{MONTH})\b(?:\s+(?P<year>(?:19|20)\d\d))?\s*[?.!]*\s*$", re.I)
_SHORT = re.compile(
    rf"^\s*(?:(?:and|what about|how about|what of)\s+)?(?P<period>{MONTH})\b(?:\s+(?P<year>(?:19|20)\d\d))?\s*[?.!]*\s*$", re.I)
# "Actually, I meant March." / "No, March." / "Sorry, make that March 2025": the previous lookup with its period replaced.
_CORRECTS = re.compile(
    rf"^\s*(?:(?:actually|no|sorry|wait|oh|hold on|um|uh)[,.]?\s+)*(?:(?:i\s+)?(?:meant|mean|said)\s+|make that\s+|i was asking (?:about|for)\s+)?"
    rf"(?:the\s+)?(?P<period>{MONTH})\b(?:\s+(?P<year>(?:19|20)\d\d))?\s*[?.!]*\s*$", re.I)
_CORRECTION_CUE = re.compile(r"^\s*(?:(?:actually|no|sorry|wait|oh|hold on)\b|.*\b(?:meant|mean|said|make that|i was asking)\b)", re.I)
# "the difference between them", "how much higher is it than that"... only the difference, which the engine answers for two periods.
_ASKS_DIFFERENCE = re.compile(
    r"\b(?:difference|gap|compare|comparison)\b|\bhow much\s+(?:more|less|higher|lower|bigger|smaller|larger|greater)\b", re.I)
_REFERS_TO_TWO = re.compile(r"\b(?:them|those|these|the two|both|the two of them|the two values|the two figures)\b", re.I)
_NAMES_PERIOD = re.compile(rf"\b{MONTH}\b(?!\s*(?:\d|$))", re.I)


def lookups(questions: list[str]) -> list[dict | None]:
    """For each user question, the single-period lookup it amounts to, or None. "And April?" continues the lookup before it."""
    out: list[dict | None] = []
    last: dict | None = None
    for q in questions:
        m = _LOOKUP.match(q)
        if m:
            last = {"measure": " ".join(m["measure"].split()).lower(), "period": m["period"].capitalize(), "year": m["year"]}
        elif last and _CORRECTION_CUE.match(q) and (c := _CORRECTS.match(q)):
            last = {**last, "period": c["period"].capitalize(), "year": c["year"] or last["year"]}
        elif (s := _SHORT.match(q)) and last:
            last = {**last, "period": s["period"].capitalize(), "year": s["year"] or last["year"]}
        else:
            last = None
        out.append(last)
    return out


def explicit_difference(question: str, previous_questions: list[str]) -> str | None:
    """"What is the difference between them?" -> "What is the difference between March and April revenue?" when the two
    most recent user turns were lookups of the same measure for two different periods; otherwise None."""
    if not (_ASKS_DIFFERENCE.search(question) and _REFERS_TO_TWO.search(question)) or _NAMES_PERIOD.search(question):
        return None
    seen = lookups(previous_questions)
    if len(seen) < 2 or seen[-1] is None or seen[-2] is None:
        return None
    a, b = seen[-2], seen[-1]
    if a["measure"] != b["measure"] or a["period"] == b["period"] or (a["year"] or "") != (b["year"] or ""):
        return None
    year = f" {a['year']}" if a["year"] else ""
    return f"What is the difference between {a['period']}{year} and {b['period']}{year} {a['measure']}?"


def is_correction(question: str) -> bool:
    return bool(_CORRECTION_CUE.match(question) and _CORRECTS.match(question))


def explicit_correction(question: str, previous_questions: list[str]) -> str | None:
    """"Actually, I meant March." after "What was the revenue in April?" -> "What was the revenue in March?" (user words only)."""
    if not is_correction(question):
        return None
    seen = lookups(previous_questions)
    if not seen or seen[-1] is None:
        return None
    c = _CORRECTS.match(question)
    last = seen[-1]
    year = c["year"] or last["year"]
    return f"What was the {last['measure']} in {c['period'].capitalize()}{' ' + year if year else ''}?"


def explicit_followup(question: str, previous_questions: list[str]) -> str | None:
    return explicit_difference(question, previous_questions) or explicit_correction(question, previous_questions)
