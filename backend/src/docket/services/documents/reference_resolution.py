"""Documents named by a date or an identifier instead of by name (flag `explicit_source_resolution`).

"the January 2024 and March 2024 minutes" and "RFC 8259" say which documents a question is about without using a
file name. This module decides, from VERIFIED document text only (the file name and the document's own front
matter), which eligible documents such references point to. It has no list of document types, years or labels.

Date references: "January 2024", "Jan 2024", "March 19-20, 2024", "2024-03" and a bare year. A reference points to
a document when its month and year are in the document's own title/front matter or in its file name. Identifier
references: a label and a number ("RFC 8259"). One points to a document when the file name carries the label and
number, or the front matter declares it (the number preceded by the words the label abbreviates: "Request for
Comments: 8259"). A mere mention inside the text ("obsoletes RFC 7159") never counts.

Conservative by construction: every reference must point to exactly one document and no other eligible document
may fit it equally well; otherwise nothing resolves and the question is searched as usual. It narrows, never widens:
only the candidates it is given (already inside the authorized scope) can be returned. No model, no new storage.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePath
from typing import Any, Sequence

#: Characters of a document's front matter that its "own date" is read from.
FRONT_CHARS = 400

_MONTHS = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3, "april": 4, "apr": 4, "may": 5,
    "june": 6, "jun": 6, "july": 7, "jul": 7, "august": 8, "aug": 8, "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12,
}
_M = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_Y = r"(?:19|20)\d{2}"
_FULL = re.compile(
    rf"\b(?P<m>{_M})\.?\s+(?P<d1>\d{{1,2}})(?:\s*(?:-|–|—|to|and)\s*(?P<d2>\d{{1,2}}))?(?:st|nd|rd|th)?\s*,?\s+(?P<y>{_Y})\b",
    re.I,
)
_MONTH_YEAR = re.compile(rf"\b(?P<m>{_M})\.?,?\s+(?:of\s+)?(?P<y>{_Y})\b", re.I)
_NUMERIC = re.compile(r"(?<!\d)(?P<y>(?:19|20)\d{2})[-_/.](?P<m>0[1-9]|1[0-2])(?!\d)")
_NUMERIC_REV = re.compile(r"(?<![\d/])(?P<m>0?[1-9]|1[0-2])[-/](?P<y>(?:19|20)\d{2})(?!\d)")
_YEAR_ONLY = re.compile(r"(?<![\d.])(?:19|20)\d{2}(?!\d)")
_NAME_MY = re.compile(rf"(?<![a-z])(?P<m>{_M})[\W_]*(?P<y>{_Y})(?!\d)", re.I)
_NAME_YM = re.compile(rf"(?<!\d)(?P<y>{_Y})[\W_]*(?P<m>{_M})(?![a-z])", re.I)

# An identifier reference: a label and a number ("RFC 8259"). Year-shaped numbers need an all-capitals label.
_IDENT = re.compile(r"(?<![A-Za-z0-9])(?P<label>[A-Za-z]{2,6})[ \t]?#?[ \t]?(?P<num>\d{3,6})(?![\w.-]*\d|[A-Za-z])")
_NOT_LABELS = frozenset(
    "the and for from with page pages section sections article clause chapter part year years fy fiscal since until "
    "about circa figure table version vol item line row rows of in on by at to as no number".split()
) | frozenset(_MONTHS)

_STOP = frozenset(
    "what which when where does that this with from have were been about report reported most recent between "
    "compare compared tell show give each their there than then into over under also only both other same".split()
)
_JUNK_LINE = re.compile(r"^[\s_\-–—=*#|.]*$|^\s*page\s*\d+\s*$", re.I)


@dataclass(frozen=True)
class Doc:
    """One distinct eligible document: its canonical file name, its versions and the opening text chunks."""

    key: str
    name: str
    versions: tuple[str, ...]
    opening: tuple[str, ...]  # opening chunk bodies, in position order


@dataclass(frozen=True)
class Outcome:
    keys: tuple[str, ...]  # documents resolved, in the order the question mentions them
    basis: tuple[dict[str, Any], ...]  # one entry per reference: what it was, which document, matched by what
    reason: str


def front_text(opening: Sequence[str], limit: int = FRONT_CHARS) -> str:
    """The document's own title / front matter: the first lines that say something, flattened."""
    lines = [ln.strip() for body in opening for ln in body.splitlines() if not _JUNK_LINE.match(ln)]
    return " ".join(" ".join(lines).split())[:limit]


def _dates(text: str) -> tuple[set[tuple[int, int]], set[tuple[int, int, int, int]], set[int]]:
    """(month, year) pairs, (month, year, first day, last day) dates and years written in `text`."""
    month_years: set[tuple[int, int]] = set()
    full: set[tuple[int, int, int, int]] = set()
    for m in _FULL.finditer(text):
        d1 = int(m["d1"])
        d2 = int(m["d2"]) if m["d2"] else d1
        if 1 <= d1 <= d2 <= 31:
            full.add((_MONTHS[m["m"].lower()], int(m["y"]), d1, d2))
            month_years.add((_MONTHS[m["m"].lower()], int(m["y"])))
    for m in _MONTH_YEAR.finditer(text):
        month_years.add((_MONTHS[m["m"].lower()], int(m["y"])))
    for m in _NUMERIC.finditer(text):
        month_years.add((int(m["m"]), int(m["y"])))
    years = {int(y) for y in _YEAR_ONLY.findall(text)}
    return month_years, full, years


def _name_dates(name: str) -> tuple[set[tuple[int, int]], set[int]]:
    stem = PurePath(name).stem
    month_years: set[tuple[int, int]] = set()
    for m in _NUMERIC.finditer(stem):
        month_years.add((int(m["m"]), int(m["y"])))
    for pattern in (_NAME_MY, _NAME_YM):
        for m in pattern.finditer(stem):
            month_years.add((_MONTHS[m["m"].lower()], int(m["y"])))
    years = {int(y) for y in re.findall(rf"(?<!\d)({_Y})(?!\d)", stem)}
    return month_years, years


@dataclass(frozen=True)
class _Ref:
    text: str
    kind: str  # "month" | "date" | "year"
    month: int = 0
    year: int = 0
    first: int = 0
    last: int = 0
    start: int = 0


def date_references(question: str) -> list[_Ref]:
    """The distinct dates the question writes, in order. Each stretch of text is read once (the year of
    "January 2024" is not also a bare year). A bare month ("in January") is not a reference."""
    taken: list[tuple[int, int]] = []
    refs: list[_Ref] = []

    def add(span: tuple[int, int], ref: _Ref) -> None:
        if all(span[1] <= a or span[0] >= b for a, b in taken):
            taken.append(span)
            refs.append(ref)

    def month_of(m: re.Match) -> int:
        word = m["m"]
        return 0 if word.lower() == "may" and word[0] != "M" else _MONTHS[word.lower()]  # "may" the verb

    for m in _FULL.finditer(question):
        d1, d2 = int(m["d1"]), int(m["d2"] or m["d1"])
        if month_of(m) and 1 <= d1 <= d2 <= 31:
            add(m.span(), _Ref(m.group(0), "date", month_of(m), int(m["y"]), d1, d2, m.start()))
    for m in _MONTH_YEAR.finditer(question):
        if month_of(m):
            add(m.span(), _Ref(m.group(0), "month", month_of(m), int(m["y"]), start=m.start()))
    for pattern in (_NUMERIC, _NUMERIC_REV):
        for m in pattern.finditer(question):
            add(m.span(), _Ref(m.group(0), "month", int(m["m"]), int(m["y"]), start=m.start()))
    for m in _YEAR_ONLY.finditer(question):
        add(m.span(), _Ref(m.group(0), "year", year=int(m.group(0)), start=m.start()))
    unique: dict[tuple, _Ref] = {}
    for ref in sorted(refs, key=lambda r: r.start):
        unique.setdefault((ref.kind, ref.month, ref.year, ref.first, ref.last), ref)
    return list(unique.values())


def _words(text: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z]{4,}", text.lower()):
        if w in _STOP or w in _MONTHS:
            continue
        out.add(w[:-1] if w.endswith("s") and not w.endswith("ss") else w)
    return out


def _shares_a_word(question: str, doc: Doc, front: str) -> bool:
    """The question uses a word of the document's own name or title (so a date alone is not the whole reference)."""
    return bool(_words(question) & (_words(PurePath(doc.name).stem.replace("_", " ")) | _words(front)))


def _matches(ref: _Ref, doc: Doc, front: str) -> str | None:
    """How `ref` fits `doc` ("title" or "file name"), or None."""
    f_month_years, f_full, f_years = _dates(front)
    n_month_years, n_years = _name_dates(doc.name)
    if ref.kind == "date":
        for month, year, d1, d2 in f_full:
            if (month, year) == (ref.month, ref.year) and d1 <= ref.last and ref.first <= d2:
                return "title"
        return None
    if ref.kind == "month":
        if (ref.month, ref.year) in f_month_years:
            return "title"
        return "file name" if (ref.month, ref.year) in n_month_years else None
    if ref.year in f_years:
        return "title"
    return "file name" if ref.year in n_years else None


def resolve_dates(question: str, docs: Sequence[Doc]) -> Outcome | None:
    """The documents a question's dates point to, or None. Every reference must fit exactly one document."""
    refs = date_references(question)
    if not refs or len(docs) < 2:
        return None
    fronts = {d.key: front_text(d.opening) for d in docs}
    keys: list[str] = []
    basis: list[dict[str, Any]] = []
    unmatched: list[_Ref] = []
    for ref in refs:
        fits = [(d, how) for d in docs if (how := _matches(ref, d, fronts[d.key]))]
        if len(fits) > 1:
            # A date also written in another document's front matter (a release date) is not a second candidate when
            # the question uses none of that document's own words: narrow to the documents the question also names.
            fits = [(d, how) for d, how in fits if _shares_a_word(question, d, fronts[d.key])]
        if not fits:
            unmatched.append(ref)  # a period the question asks ABOUT (data), not a document: judged below
            continue
        if len(fits) != 1:
            return None  # several fit equally well: not an identity
        doc, how = fits[0]
        if not _shares_a_word(question, doc, fronts[doc.key]):
            unmatched.append(ref)  # the date is also another document's, but the question uses none of its words
            continue
        basis.append({"reference": ref.text, "kind": "date", "document": doc.name, "matched_by": how})
        if doc.key not in keys:
            keys.append(doc.key)
    if unmatched:
        # A date no document carries ("... saving for January 2024" in "BEA's June 2024 release of Personal Income
        # and Outlays") may be a period of the data. That is only read so when it is not coordinated with a resolved
        # date ("the January and June minutes") and the question still uses a word of the one document's own name.
        if len(keys) != 1:
            return None
        ordered = sorted(refs, key=lambda r: r.start)
        for earlier, later in zip(ordered, ordered[1:]):
            gap = question[earlier.start + len(earlier.text): later.start]
            if re.fullmatch(r"\W*(?:and|or|to|vs\.?|versus|with|through|&)?\W*", gap, re.I):
                return None  # "the January 2024 and June 2024 minutes": the missing one is a document, not a period
    if len(keys) == 1:
        # One document needs more than a date: the question must also use a word of its own name or title.
        only = next(d for d in docs if d.key == keys[0])
        if not _shares_a_word(question, only, fronts[only.key]):
            return None
    if keys and _names_another_document(question, docs, keys, fronts):
        return None
    return Outcome(tuple(keys), tuple(basis), "documents identified by the dates in their titles or file names")


def _names_another_document(question: str, docs: Sequence[Doc], keys: list[str], fronts: dict[str, str]) -> bool:
    """The question uses a word that belongs to the file name of exactly one OTHER document and to nothing of the resolved ones
    ("In 2023 ... the NASA data ... the NOAA data"): a date matched in a title is then not the question's identity of a
    document, because the question also names sources the date does not point to."""
    stems = {d.key: _words(PurePath(d.name).stem.replace("_", " ")) for d in docs}
    held = {w for d in docs if d.key in keys for w in stems[d.key] | _words(fronts[d.key])}
    asked = _words(question)
    for d in docs:
        if d.key in keys:
            continue
        for word in (asked & stems[d.key]) - held:
            if sum(word in other for other in stems.values()) == 1:
                return True
    return False


def identifier_references(question: str) -> list[tuple[str, str, str]]:
    """(text, label, number) for each label-and-number reference, in order, without duplicates."""
    out: dict[tuple[str, str], str] = {}
    for m in _IDENT.finditer(question):
        label, number = m["label"], m["num"]
        if label.lower() in _NOT_LABELS:
            continue
        if re.fullmatch(_Y, number) and not label.isupper():
            continue
        out.setdefault((label.lower(), number), m.group(0))
    return [(text, label, number) for (label, number), text in out.items()]


def declares(front: str, label: str, number: str) -> bool:
    """The front matter declares itself `label number`: the number stands right after the words `label` abbreviates
    ("Request for Comments: 8259" for RFC 8259). Any other mention of the number is not a declaration."""
    for m in re.finditer(rf"(?<![\w.]){re.escape(number)}(?!\w)", front):
        words = re.findall(r"[A-Za-z]+", front[: m.start()])
        while words and words[-1].lower() in ("no", "number", "nr"):
            words.pop()
        tail = words[-len(label):]
        if len(tail) == len(label) and "".join(w[0] for w in tail).lower() == label:
            return True
    return False


def resolve_identifiers(question: str, docs: Sequence[Doc]) -> Outcome | None:
    refs = identifier_references(question)
    if not refs or not docs:
        return None
    fronts = {d.key: front_text(d.opening, 1500) for d in docs}
    keys: list[str] = []
    basis: list[dict[str, Any]] = []
    for text, label, number in refs:
        fits: list[tuple[Doc, str]] = []
        for d in docs:
            stem = PurePath(d.name).stem.lower()
            if re.search(rf"(?<![a-z]){re.escape(label)}[\W_]*{re.escape(number)}(?!\d)", stem):
                fits.append((d, "file name"))
            elif declares(fronts[d.key], label, number):
                fits.append((d, "front matter"))
        if len(fits) != 1:
            return None
        doc, how = fits[0]
        basis.append({"reference": text, "kind": "identifier", "document": doc.name, "matched_by": how})
        if doc.key not in keys:
            keys.append(doc.key)
    return Outcome(tuple(keys), tuple(basis), "documents identified by an identifier in their file names or front matter")


def resolve(question: str, docs: Sequence[Doc]) -> Outcome | None:
    """Identifiers first (more specific), then dates."""
    return resolve_identifiers(question, docs) or resolve_dates(question, docs)


# ---------------------------------------------------------------- title / author / date questions

_ASKS_METADATA = re.compile(
    r"\b(?:(?:titles?|authors?)\s+of"
    r"|what(?:'s|\s+is|\s+are|\s+was|\s+were)\s+(?:the\s+)?(?:full\s+|official\s+|exact\s+)?names?\s+of\s+(?:the|this|that)\s+"
    r"(?:document|file|paper|report|standard|specification)"
    r"|what\s+(?:is|are|was|were)\s+[^?.]{1,60}?\s+called"
    r"|who\s+(?:wrote|authored|is\s+the\s+author|are\s+the\s+authors|were\s+the\s+authors)"
    r"|when\s+(?:was|were)\s+[^?.]{1,60}?\s+(?:published|dated|issued|released|written|authored))\b",
    re.I,
)
# "the title of Section 8", "the author of the borrower": a part of a document or a party, not the document itself.
_NOT_THE_DOCUMENT = re.compile(
    r"\b(?:titles?|authors?)\s+of\s+(?:the\s+)?(?:section|clause|article|chapter|part|paragraph|exhibit|schedule|"
    r"appendix|table|figure|page|property|land|vehicle|borrower|lender|party|parties|company|employee|tenant|landlord|"
    r"person|officer|director|seller|buyer|licensor|licensee)",
    re.I,
)


def asks_document_metadata(question: str) -> bool:
    """True when the question asks for the title, author, publication date or name of a document (a small,
    conservative set of patterns)."""
    return bool(_ASKS_METADATA.search(question)) and not _NOT_THE_DOCUMENT.search(question)


#: A front-matter chunk of at least this many words is the document's front on its own.
FRONT_ENOUGH_WORDS = 60


def front_chunks(openings: Sequence[tuple[str, str]], count: int = 2) -> list[str]:
    """Ids of a document's front-matter chunks, by position: the first chunk that says something (not a rule line or
    a page number), and the next one only when that one is short. `openings` are (chunk id, body) in position order."""
    out: list[str] = []
    words = 0
    for chunk_id, body in openings:
        n = len(front_text([body], 10**6).split())
        if n < 4:
            continue
        out.append(chunk_id)
        words += n
        if len(out) == count or words >= FRONT_ENOUGH_WORDS:
            break
    return out
