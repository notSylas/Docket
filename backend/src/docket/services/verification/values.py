"""Reading numbers, dates, governing-law jurisdictions and party names out of
free text, conservatively. Anything that cannot be read one way is left out, so
a missing value means "do not judge", never "wrong"."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

STOPWORDS = frozenset(
    ["a", "an", "and", "are", "as", "at", "be", "been", "by", "for", "from", "has", "have", "in", "is", "it", "its", "of", "on", "or", "shall", "that", "the", "their", "this", "to", "was", "were", "will", "with", "which", "who", "under", "per", "each", "any", "all", "such", "than", "then", "also", "may", "must", "not", "no", "can", "other", "upon", "into", "out", "over", "within", "between", "both", "either", "neither", "only"]
)

_CODES = "USD|GBP|EUR|INR|JPY|CNY|CHF|AUD|CAD|NZD|SGD|HKD|SEK|NOK|DKK|ZAR|AED|BRL|MXN|KRW"
_SYMBOLS = {"$": "$", "£": "GBP", "€": "EUR", "₹": "INR"}
DOLLARS = frozenset({"$", "USD", "CAD", "AUD", "NZD", "SGD", "HKD"})
_SCALES = {
    "thousand": Decimal(10) ** 3, "k": Decimal(10) ** 3, "million": Decimal(10) ** 6, "mm": Decimal(10) ** 6,
    "m": Decimal(10) ** 6, "billion": Decimal(10) ** 9, "bn": Decimal(10) ** 9, "b": Decimal(10) ** 9,
}
_TIME_UNITS = frozenset(
    ["day", "days", "month", "months", "year", "years", "week", "weeks", "hour", "hours", "business-day", "business-days"]
)
_WORD_NUMBERS = {
    w: Decimal(n) for w, n in (
        ("two", 2), ("three", 3), ("four", 4), ("five", 5), ("six", 6), ("seven", 7), ("eight", 8),
        ("nine", 9), ("ten", 10), ("eleven", 11), ("twelve", 12), ("fifteen", 15), ("twenty", 20),
        ("thirty", 30), ("forty", 40), ("fifty", 50), ("sixty", 60), ("seventy", 70), ("eighty", 80),
        ("ninety", 90), ("hundred", 100),
    )
}
_REF_BEFORE_RE = re.compile(
    r"(?:article|section|clause|sec\.?|paragraph|para\.?|exhibit|schedule|page|pages|appendix|annex|§|no\.?|#|item|row)\s*$",
    re.IGNORECASE,
)

_NUM_RE = re.compile(
    rf"""(?:(?P<cur1>[$£€₹]|(?:{_CODES})(?![A-Za-z]))\s?)?
         (?P<num>\d{{1,3}}(?:,\d{{3}})+(?:\.\d+)?|\d+(?:\.\d+)?)
         (?:\s?(?P<pct>%|percent\b|per\s?cent\b))?
         (?:\s?(?P<scale>thousand|million|billion|bn|mm|k|m|b)\b)?
         (?:\s?(?P<cur2>(?:{_CODES})(?![A-Za-z])))?""",
    re.IGNORECASE | re.VERBOSE,
)
_WORD_NUM_RE = re.compile(
    r"\b(" + "|".join(_WORD_NUMBERS) + r")(?:\s*\(\s*\d[\d,]*\s*\))?[\s-]+(" + "|".join(sorted(_TIME_UNITS, key=len, reverse=True)) + r")\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class NumberMention:
    value: Decimal  # with any scale word applied
    mantissa: Decimal  # as written, before a scale word
    currency: str | None  # "$" (a dollar of unstated country), a code, or None
    percent: bool
    time_unit: str | None  # "day", "month", "year", ...
    scaled: bool
    context: frozenset[str]
    raw: str

    @property
    def unit_key(self) -> str | None:
        if self.percent:
            return "%"
        return self.currency or self.time_unit


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z][a-z'-]+", text.lower())


def content_words(text: str) -> frozenset[str]:
    return frozenset(w for w in _tokens(text) if w not in STOPWORDS and len(w) > 2)


_CURRENCY_WORDS = frozenset(c.lower() for c in _CODES.split("|"))
WINDOW_WORDS = 6


def stems(words) -> frozenset[str]:
    return frozenset(w[:6] for w in words)


def window_words(before: str, after: str) -> frozenset[str]:
    """Content words within a few words of a value: what the value is about."""
    before = re.split(r"[.;:!?]\s", before)[-1]
    after = re.split(r"[.;:!?]\s", after)[0]
    near = _tokens(before)[-WINDOW_WORDS:] + _tokens(after)[:WINDOW_WORDS]
    skip = STOPWORDS | _CURRENCY_WORDS | _TIME_UNITS | _WORD_NUMBERS.keys() | {"one"}
    return frozenset(w for w in near if w not in skip and len(w) > 2)


def _unit_word(rest: str) -> str | None:
    m = re.match(r"\)?\s*([A-Za-z-]+)", rest)
    if not m:
        return None
    word = m.group(1).lower()
    if word not in _TIME_UNITS:
        return None
    return word.replace("business-", "").rstrip("s")


def parse_numbers(text: str) -> list[NumberMention]:
    """Numbers with their stated unit. Section references, years, ordinals and
    numbers inside dates are skipped (mask dates with `mask_dates` first)."""
    out: list[NumberMention] = []
    work = text
    for m in _NUM_RE.finditer(work):
        start, end = m.span()
        if _REF_BEFORE_RE.search(work[max(0, start - 14) : start]):
            continue
        if start > 0 and (work[start - 1].isalnum() or work[start - 1] in "_#"):
            continue
        if re.match(r"\.\s+[A-Z]", work[end:]) and (start == 0 or work[start - 1] in '"\u201c('):
            continue  # a heading number such as "4. RELATIONSHIP OF THE PARTIES"
        if start > 1 and work[start - 1] in "-/" and work[start - 2].isalnum():
            continue  # an identifier or range such as "SO-4037", not a quantity
        if end < len(work) and (work[end : end + 1].isalpha() and not m.group("scale") and not m.group("cur2")
                                and re.match(r"(st|nd|rd|th)\b", work[end:], re.IGNORECASE)):
            continue
        if end < len(work) and work[end] == "." and end + 1 < len(work) and work[end + 1].isdigit():
            continue
        digits = m.group("num")
        try:
            mantissa = Decimal(digits.replace(",", ""))
        except InvalidOperation:
            continue
        currency = None
        if m.group("cur1"):
            currency = _SYMBOLS.get(m.group("cur1"), m.group("cur1").upper())
        if m.group("cur2"):
            currency = currency or m.group("cur2").upper()
        percent = bool(m.group("pct"))
        scale = (m.group("scale") or "").lower()
        # A bare 4-digit integer with no unit is treated as a year, not a quantity.
        if (not currency and not percent and not scale and "," not in digits and "." not in digits
                and len(digits) == 4 and 1800 <= int(digits) <= 2200):
            continue
        # "m"/"b"/"k" only count as scales next to a currency.
        if scale in {"m", "b", "k", "mm"} and not currency:
            scale = ""
        value = mantissa * _SCALES[scale] if scale else mantissa
        unit = None if (percent or currency) else _unit_word(work[end:])
        ctx = window_words(work[:start], work[end:])
        out.append(NumberMention(value, mantissa, currency, percent, unit, bool(scale), ctx, m.group(0).strip()))
    for m in _WORD_NUM_RE.finditer(text):
        unit = m.group(2).lower().rstrip("s").replace("business-", "")
        value = _WORD_NUMBERS[m.group(1).lower()]
        if any(n.value == value and n.time_unit == unit for n in out):
            continue  # "ninety (90) days": already read from the digits
        out.append(NumberMention(value, value, None, False, unit, False,
                                 window_words(text[: m.start()], text[m.end() :]), m.group(0)))
    return out


# ---------------------------------------------------------------- dates

_MONTHS = {
    m: i for i, names in enumerate(
        ("january jan", "february feb", "march mar", "april apr", "may", "june jun", "july jul",
         "august aug", "september sep sept", "october oct", "november nov", "december dec"), 1
    ) for m in names.split()
}
_MON = "|".join(sorted(_MONTHS, key=len, reverse=True))
_DATE_RES = (
    re.compile(rf"\b(?P<m>{_MON})\.?\s+(?P<d>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?P<y>\d{{4}})\b", re.IGNORECASE),
    re.compile(rf"\b(?P<d>\d{{1,2}})(?:st|nd|rd|th)?(?:\s+day)?(?:\s+of)?\s+(?P<m>{_MON})\.?,?\s+(?P<y>\d{{4}})\b", re.IGNORECASE),
    re.compile(r"\b(?P<y>\d{4})-(?P<mn>\d{2})-(?P<d>\d{2})\b"),
    re.compile(r"\b(?P<a>\d{1,2})[/.-](?P<b>\d{1,2})[/.-](?P<y>\d{4})\b"),
)


@dataclass(frozen=True)
class DateMention:
    isos: frozenset[str]  # one value, or two when day/month order is ambiguous
    span: tuple[int, int]
    context: frozenset[str]


def _iso(y: int, m: int, d: int) -> str | None:
    try:
        return date(y, m, d).isoformat()
    except ValueError:
        return None


def parse_dates(text: str) -> list[DateMention]:
    raw: list[tuple[tuple[int, int], frozenset[str]]] = []
    for n, rx in enumerate(_DATE_RES):
        for m in rx.finditer(text):
            if any(s < m.end() and m.start() < e for (s, e), _ in raw):
                continue
            g = m.groupdict()
            if n == 3:
                a, b, y = int(g["a"]), int(g["b"]), int(g["y"])
                isos = {i for i in (_iso(y, a, b), _iso(y, b, a)) if i}
            elif n == 2:
                isos = {i for i in (_iso(int(g["y"]), int(g["mn"]), int(g["d"])),) if i}
            else:
                isos = {i for i in (_iso(int(g["y"]), _MONTHS[g["m"].lower().rstrip(".")], int(g["d"])),) if i}
            if isos:
                raw.append((m.span(), frozenset(isos)))
    blank = text
    for (s, e), _ in raw:
        blank = blank[:s] + " " * (e - s) + blank[e:]
    found = []
    for (s, e), isos in sorted(raw):
        found.append(DateMention(isos, (s, e), window_words(blank[:s], blank[e:])))
    return found


def mask_dates(text: str) -> str:
    out = text
    for d in sorted(parse_dates(text), key=lambda d: -d.span[0]):
        out = out[: d.span[0]] + " " * (d.span[1] - d.span[0]) + out[d.span[1] :]
    return out


# ------------------------------------------------------- governing law

_PLACE = r"(?:[A-Z][A-Za-z.]+(?:\s+(?:of\s+|and\s+)?[A-Z][A-Za-z.]+){0,3})"
_LAW_RES = (
    # "governed by ... the laws of X", also "construed/enforced/interpreted ... in accordance with the laws of X"
    re.compile(rf"\b(?:governed|construed|interpreted|enforced)\b[^.;]{{0,160}}?\blaws?\s+of\s+(?:the\s+)?(?P<j>{_PLACE})"),
    re.compile(rf"\blaws?\s+of\s+(?:the\s+)?(?P<j>{_PLACE})\s+(?:shall\s+)?govern"),
    re.compile(rf"\bgoverned\s+by\s+(?:the\s+)?(?P<j>{_PLACE})\s+law"),
    re.compile(rf"\bgoverning\s+law\s+(?:is|shall\s+be|will\s+be)\s+(?:that\s+of\s+|the\s+laws?\s+of\s+)?(?:the\s+)?(?P<j>{_PLACE})"),
    re.compile(rf"\blaws?\s+that\s+governs?\b[^.;]{{0,120}}?\bis\s+(?:the\s+)?(?P<j>{_PLACE})"),
    re.compile(rf"\bgoverned\s+by\s+the\s+law\s+of\s+(?:the\s+)?(?P<j>{_PLACE})"),
)
_PLACE_PREFIX_RE = re.compile(r"^(?:the\s+)?(?:state|commonwealth|province|republic|kingdom)\s+of\s+", re.IGNORECASE)
_PLACE_STOP = frozenset(["law", "laws", "without", "agreement", "contract", "and", "or", "in", "at", "as", "to", "this", "that"])
LAW_CUE_RE = re.compile(r"\bgovern(?:ed|ing|s)?\b|\bgoverning\s+law\b|\blaws?\s+of\b", re.IGNORECASE)


def normalize_place(raw: str) -> str:
    text = _PLACE_PREFIX_RE.sub("", raw.strip().strip(".,;:\"'()"))
    words = text.split()
    while words and words[-1].lower() in _PLACE_STOP:
        words.pop()
    return " ".join(words).casefold()


def parse_jurisdictions(text: str) -> list[str]:
    found: list[str] = []
    for rx in _LAW_RES:
        for m in rx.finditer(text):
            place = normalize_place(m.group("j"))
            if place and place not in found:
                found.append(place)
    return found


# ---------------------------------------------------------------- parties

_SUFFIX = r"(?:Inc|Incorporated|Corp|Corporation|Co|Company|LLC|L\.L\.C|LLP|LP|Ltd|Limited|PLC|S\.A|GmbH|AG|N\.V|B\.V|Pty|Holdings?)"
_NAME_RE = re.compile(
    rf"\b((?:[A-Z][A-Za-z0-9&'.-]*\s+){{0,5}}[A-Z][A-Za-z0-9&'.-]*,?\s+{_SUFFIX}\b\.?)"
)
_NAME_SUFFIX_RE = re.compile(rf",?\s+{_SUFFIX}\b\.?$", re.IGNORECASE)
_LEAD_WORDS = frozenset(["the", "this", "that", "between", "and", "by", "with", "of", "among", "to", "from", "under", "a", "an"])
ROLE_CUE_RE = re.compile(
    r"\b(?:between|by\s+and|counterpart(?:y|ies)|part(?:y|ies)|licensor|licensee|distributor|supplier|customer|"
    r"vendor|buyer|seller|lessor|lessee|employer|employee|franchisor|franchisee|company|provider|client|"
    r"manufacturer|agent|principal)\b", re.IGNORECASE,
)


def distinctive_tokens(name: str) -> frozenset[str]:
    base = _NAME_SUFFIX_RE.sub("", name.strip())
    return frozenset(
        t for t in re.findall(r"[a-z0-9]+", base.lower()) if t not in STOPWORDS and t not in _LEAD_WORDS and len(t) > 1
    )


def parse_party_names(text: str) -> list[str]:
    names = []
    for m in _NAME_RE.finditer(text):
        words = m.group(1).split()
        while words and words[0].lower().strip(",") in _LEAD_WORDS | {"The"}:
            words.pop(0)
        name = " ".join(words).strip(" ,")
        if name and distinctive_tokens(name) and name not in names:
            names.append(name)
    return names


def norm_ws(text: str) -> str:
    return " ".join(text.split())
