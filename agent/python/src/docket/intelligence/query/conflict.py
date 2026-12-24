"""INT-08: a deterministic check that retrieved passages disagree about the quantity a question asks for.

Pure functions, no model. A *fact* is one number inside one clause (a sentence cut at commas, semicolons, brackets and
"and"/"but"; a comma inside a number such as 2,310 is not a cut, INT-09) that is about the question: the clause holds every content word of the question (all of them when there are four or
fewer, all but one otherwise) and every capitalised name in it, carries no period other than the one the question names (and,
when the question names none, carries no period at all), and is not a table row. Two facts disagree when they come from different
clauses, have different values and do not name different units. Years, dates, the question's own numbers and numbers in
sentences that the injection screen flagged are never facts. It is conservative on purpose: a restatement inside one clause
("corrected from 146 to 164"), different periods (June / July, 2024 / 2025), different units (euros / units) and different
entities never count. Unmatched wording (a paraphrase that does not repeat the question's words) is not detected here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Iterable

from docket.intelligence.query import injection

_STOP = frozenset("""the a an of in on at to for from by with and or but is are was were be been being do does did has have had how what which who whom whose
when where why many much any some there their this that these those it its as than then also about into over under per each every all total number
amount count figure value level rate please tell give show find state report list name stated reported recorded""".split())
_MONTHS = ("january february march april may june july august september october november december jan feb mar apr jun jul aug sep sept oct nov dec "
           "monday tuesday wednesday thursday friday saturday sunday").split()
_PERIOD = re.compile(r"\b(?:" + "|".join(_MONTHS) + r"|q[1-4]|h[12]|fy\s?\d{2,4}|(?:19|20)\d{2}|(?:first|second|third|fourth)\s+(?:quarter|half)|"
                     r"week|weeks|today|yesterday|annual|monthly|weekly|daily|year|quarter)\b", re.I)
_NUM = re.compile(r"(?<![\w.,-])([\$\u20ac\u00a3]?)(\d[\d,]*(?:\.\d+)?)(%?)(?![\w])")
_CLAUSE = re.compile(r"\s*(?:(?<!\d),|,(?!\d)|[;()\[\]:]|\s(?:and|but|while|whereas|although)\s)\s*", re.I)
_YEARISH = re.compile(r"^(?:19|20)\d{2}$")
_UNIT_SKIP = frozenset("as in of for at on by to the a an and or from per with was were is are that which".split())


@dataclass(frozen=True)
class Conflict:
    first: Decimal
    second: Decimal
    first_chunk: str
    second_chunk: str


def _stem(word: str) -> str:
    """First five letters of the word with its inflection removed (carried / carry, passengers / passenger meet)."""
    if len(word) > 4 and word.endswith(("ied", "ies")):
        word = word[:-3] + "y"
    elif len(word) > 5 and word.endswith("ing"):
        word = word[:-3]
    elif len(word) > 4 and word.endswith("ed"):
        word = word[:-2]
    elif len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        word = word[:-1]
    return word[:5]


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z][a-z'-]+", text.casefold())


def _content(text: str) -> set[str]:
    return {_stem(w) for w in _words(text) if len(w) > 2 and w not in _STOP and not _PERIOD.fullmatch(w)}


def _periods(text: str) -> set[str]:
    return {re.sub(r"\s+", "", m.group(0).casefold()) for m in _PERIOD.finditer(text)}


def _value(text: str) -> Decimal | None:
    try:
        return Decimal(text.replace(",", "")).normalize()
    except InvalidOperation:
        return None


def _question_entities(question: str) -> set[str]:
    out = set()
    for m in re.finditer(r"\b[A-Z][A-Za-z0-9'&-]{2,}\b", question):
        before = question[:m.start()].rstrip()
        if not before or before[-1] in ".!?":
            continue
        word = m.group(0).casefold()
        if word in _STOP or _PERIOD.fullmatch(word):
            continue
        out.add(_stem(word))
    return out


def _facts(question: str, chunk_id: str, text: str, detail: bool = False) -> list[tuple]:
    """``(value, unit, chunk id, clause key)`` for each number that is a fact about the question in ``text`` (SEC-2: with ``detail``,
    the clause itself and its periods are appended: ``(..., clause, periods)``)."""
    q_content = _content(question)
    if len(q_content) < 2:
        return []
    need = len(q_content) if len(q_content) <= 4 else len(q_content) - 1
    q_entities = _question_entities(question)
    q_periods = _periods(question)
    q_figures = {v for m in _NUM.finditer(question) if (v := _value(m.group(2))) is not None}
    flagged = [(s.start, s.end) for s in injection.flagged_spans(text)]
    out = []
    for n, (start, end) in enumerate(injection._segments(text)):  # noqa: SLF001 -- the same sentence cut as the screen
        if any(start >= a and end <= b for a, b in flagged):
            continue
        sentence = text[start:end]
        if not sentence.strip() or "|" in sentence or "\t" in sentence:
            continue
        for k, clause in enumerate(_split(sentence)):
            numbers = [m for m in _NUM.finditer(clause)]
            figures = [(m, v) for m in numbers if (v := _value(m.group(2))) is not None
                       and v not in q_figures and not (_YEARISH.match(m.group(2)) and not m.group(1) and not m.group(3))]
            if len(figures) != 1:
                continue
            m, v = figures[0]
            if re.search(r"\b(?:" + "|".join(_MONTHS) + r")\b", clause[m.end():m.end() + 12], re.I) and not m.group(1):
                continue  # "12 March": a date, not a quantity
            if len(_content(clause) & q_content) < need:
                continue
            if not q_entities <= _content(clause):
                continue
            found = _periods(clause)
            if (q_periods and (not found or not found <= q_periods)) or (not q_periods and found):
                continue
            tail = re.match(r"\s*([A-Za-z]+)", clause[m.end():])
            unit = m.group(1) + m.group(3)
            if not unit and tail and tail.group(1).casefold() not in _UNIT_SKIP:
                unit = _stem(tail.group(1).casefold())
            out.append((v, unit, chunk_id, (chunk_id, n, k), clause.strip(), found) if detail else (v, unit, chunk_id, (chunk_id, n, k)))
    return out


def _split(sentence: str) -> list[str]:
    return [p for p in _CLAUSE.split(sentence) if p and p.strip()]


def find_conflicts(question: str, passages: Iterable[tuple[str, str]], limit: int = 3) -> list[Conflict]:
    """Disagreements between facts of ``passages`` (``(chunk id, text)``) about the question's quantity; at most ``limit``."""
    facts = [f for cid, text in passages for f in _facts(question, cid, text or "")]
    found: list[Conflict] = []
    seen: set[frozenset] = set()
    for i, a in enumerate(facts):
        for b in facts[i + 1:]:
            if a[0] == b[0] or a[3] == b[3] or (a[1] and b[1] and a[1] != b[1]):
                continue
            key = frozenset((a[0], b[0]))
            if key in seen:
                continue
            seen.add(key)
            found.append(Conflict(a[0], b[0], a[2], b[2]))
            if len(found) >= limit:
                return found
    return found


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def table_cells(question: str, text: str) -> list[Decimal]:
    """R1: values of the markdown-table cells that sit in the row the question names (the row label's words are all question words
    or names) under a column whose header words are all question words. Several columns may qualify (the question's measure is not
    pinned to one header); every such cell is a candidate, so a figure that is none of them competes with the table. Empty when the
    text has no table row for the question's entity."""
    q_content = _content(question)
    if len(q_content) < 2 or "|" not in text:
        return []
    out: set[Decimal] = set()
    header: list[str] | None = None
    for line in text.splitlines():
        if not line.strip().startswith("|"):
            header = None
            continue
        cells = _cells(line)
        if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            continue
        if header is None:
            header = cells
            continue
        label = _content(cells[0]) if cells else set()
        if not label or not label <= q_content or not _question_entities(question) & label:
            continue
        for h, cell in zip(header[1:], cells[1:]):
            hw = _content(h)
            m = _NUM.fullmatch(cell.replace(" ", ""))
            if hw and hw <= q_content and m and (v := _value(m.group(2))) is not None:
                out.add(v)
    return sorted(out)


def question_values(question: str, passages: Iterable[tuple[str, str]]) -> list[Decimal]:
    """Values of the facts of ``passages`` about the question's quantity (the same fact test as `find_conflicts`), plus the table
    cells of the question's row (`table_cells`), sorted, distinct."""
    items = [(cid, text or "") for cid, text in passages]
    return sorted({f[0] for cid, text in items for f in _facts(question, cid, text)} | {v for _cid, text in items for v in table_cells(question, text)})
