"""Source-supported projections of a table's headers and labels (pure functions, no database, no engine).

Each helper recovers a fact the source itself prints but the flat column list loses, and never invents one:

* `propagate_header_years`: a printed table states the year once, as a spanning cell over several month columns
  (Tasi: header hierarchy recovery from spanning cells). The stored column names keep the year on only some of them;
  the rest follow by consecutive-month continuity, accepted only when every explicit year in the run agrees.
* `source_aliases`: an acronym the source defines in parentheses ("Personal consumption expenditures (PCE)") whose
  letters are the initials of the words before it (HiTab: row and column hierarchies carry the entity vocabulary).
* `measure_qualifiers` / `units_in`: the kind of quantity a column holds (level, change, percent change, index, rate)
  and its unit and scale, read from a closed lexicon in the header, caption or section path (W3C Data Cube: dimension,
  measure, unit and attribute are separate, and a measure is only comparable to a measure of the same kind and unit).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

_MONTHS = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3, "april": 4, "apr": 4, "may": 5,
    "june": 6, "jun": 6, "july": 7, "jul": 7, "august": 8, "aug": 8, "september": 9, "sept": 9, "sep": 9,
    "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12,
}
_MONTH_ONLY = re.compile(
    r"^\s*(?P<m>" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")\b\.?(?:\s+[a-z]\b\.?)?(?:\s*,?\s*(?P<y>(?:19|20)\d{2}))?"
    r"(?:\s+[a-z]\b\.?)?\s*$", re.IGNORECASE)
_YEAR = re.compile(r"(?<![\w.])((?:19|20)\d{2})(?![\w])")
# a year that labels a price base, not a data period: "(2017)", "2017=100", "chained 2017", "constant 2015", "base year 2012"
BASE_YEAR = re.compile(
    r"\(\s*(?:19|20)\d{2}\s*(?:=\s*\d+)?\s*\)|(?:19|20)\d{2}\s*=\s*\d+|=\s*(?:19|20)\d{2}"
    r"|\b(?:chained|constant|base(?:\s+year)?|fixed)\s+(?:\(\s*)?(?:19|20)\d{2}\)?", re.IGNORECASE)


def data_years(text: str) -> list[str]:
    """Years a text states as periods: price-base labels are removed first."""
    return _YEAR.findall(BASE_YEAR.sub(" ", text))


def _month_part(part: str) -> tuple[int, str | None] | None:
    m = _MONTH_ONLY.match(part)
    if not m:
        return None
    return _MONTHS[m.group("m").lower()], m.group("y")


def propagate_header_years(parts_per_column: Sequence[Sequence[str]]) -> list[tuple[str | None, str]]:
    """Year and provenance per column, left to right.

    A column whose header parts hold a month-only part (footnote letters such as "r" or "p" ignored) joins a run with
    the neighbours that share its other header parts and whose month follows the previous one directly. Within a run
    the year increases whenever the month sequence wraps December to January. Explicit years are anchors; the run is
    resolved only when it has one and every anchor agrees with the sequence. Provenance is ``explicit``,
    ``inferred_by_sequence`` or ``unresolved`` (no year is guessed). Several independent runs are handled.
    """
    n = len(parts_per_column)
    out: list[tuple[str | None, str]] = [(None, "unresolved")] * n
    info: list[tuple[int, str | None, tuple] | None] = []
    for index, parts in enumerate(parts_per_column):
        month = None
        for part in parts:
            month = _month_part(part)
            if month:
                break
        years = {y for part in parts for y in data_years(part)}
        if month is None:
            if len(years) == 1:
                out[index] = (next(iter(years)), "explicit")
            info.append(None)
            continue
        explicit = month[1] or (next(iter(years)) if len(years) == 1 else None)
        if len(years) > 1:
            explicit = None
        rest = tuple(p for p in parts if not _month_part(p) and not (data_years(p) and not re.sub(r"[\d\s/,.]+", "", p)))
        info.append((month[0], explicit, rest))
    index = 0
    while index < n:
        if info[index] is None:
            index += 1
            continue
        end = index + 1
        while end < n and info[end] is not None and info[end][2] == info[index][2] \
                and (info[end][0] - info[end - 1][0]) % 12 == 1:
            end += 1
        run = range(index, end)
        offset, bases = 0, set()
        offsets = []
        for position in run:
            if position > index and info[position][0] <= info[position - 1][0]:
                offset += 1
            offsets.append(offset)
            if info[position][1]:
                bases.add(int(info[position][1]) - offset)
        if len(bases) == 1:
            base = next(iter(bases))
            for position, shift in zip(run, offsets, strict=True):
                out[position] = (str(base + shift), "explicit" if info[position][1] else "inferred_by_sequence")
        else:  # no anchor, or anchors that disagree with the sequence: nothing is guessed
            for position in run:
                if info[position][1]:
                    out[position] = (info[position][1], "explicit")
        index = end
    return out


# --- source-defined aliases ---------------------------------------------------------------------------------------
_SMALL = frozenset("of and for the in on to a an & de".split())
_DEFINITION = re.compile(r"\(\s*([A-Za-z][A-Za-z0-9&.-]{1,9})\s*\)")


def source_aliases(texts: Iterable[str]) -> dict[str, tuple[str, ...]]:
    """Acronym (lowercase) -> expansion words (lowercase), from ``Words Before (ACR)`` definitions only.

    The acronym letters must be the initials of the words just before the parenthesis, small words (of, and, for ...)
    may be skipped. An acronym defined two different ways is dropped. Nothing is built in.
    """
    found: dict[str, tuple[str, ...]] = {}
    conflicted: set[str] = set()
    for text in texts:
        for m in _DEFINITION.finditer(text):
            acr = re.sub(r"[^A-Za-z0-9]", "", m.group(1)).lower()
            if len(acr) < 2 or not acr.isalpha():
                continue
            before = re.findall(r"[A-Za-z0-9]+", text[:m.start()].lower())
            letters = list(acr)
            taken: list[str] = []
            ok = False
            for word in reversed(before):
                if not letters:
                    ok = True
                    break
                if word[0] == letters[-1]:
                    letters.pop()
                    taken.append(word)
                elif word in _SMALL:
                    taken.append(word)
                else:
                    break
            ok = ok or not letters
            if not ok or letters:
                continue
            while taken and taken[0] in _SMALL:  # small words trailing the expansion are not part of it
                taken.pop(0)
            expansion = tuple(reversed(taken))
            if acr in found and found[acr] != expansion:
                conflicted.add(acr)
            found.setdefault(acr, expansion)
    return {k: v for k, v in found.items() if k not in conflicted}


# --- measure qualifiers and units ---------------------------------------------------------------------------------
SPECIAL_QUALIFIERS = frozenset({"change", "percent_change", "index", "rate"})
_PERCENT_CHANGE = re.compile(r"\b(?:percent(?:age)?|pct)\s+change\b|%\s*change\b|\bchange\b[^.;]{0,30}?\b(?:percent|in percent)\b", re.IGNORECASE)
_PERCENT = re.compile(r"%|\bpercent(?:age)?\b", re.IGNORECASE)
_CHANGE = re.compile(r"\bchange[ds]?\b|\bincrease[ds]?\b|\bdecrease[ds]?\b", re.IGNORECASE)
_INDEX = re.compile(r"\bindex(?:es)?\b|\b(?:19|20)\d{2}\s*=\s*100\b", re.IGNORECASE)
_RATE = re.compile(r"\brates?\b", re.IGNORECASE)
_LEVEL_WORDS = re.compile(r"\b(?:amount|level|dollars?|euros?|usd|billions?|millions?|thousands?|trillions?)\b", re.IGNORECASE)
_SCALE = re.compile(r"\b(thousand|million|billion|trillion)s?\b", re.IGNORECASE)
_BARE_UNIT = re.compile(r"\b(dollar|euro|pound|rupee|megawatthour|kilowatthour|gigawatthour|ton|tonne|barrel|unit|percent)s?\b", re.IGNORECASE)


def measure_qualifiers(texts: Iterable[str], *, strict: bool = False) -> frozenset[str]:
    """Closed-lexicon qualifiers of a measure: change, percent_change, index, rate, else level.

    ``strict`` ignores a bare "percent" / "%" (only "percent change" counts), for reading a question."""
    text = " ; ".join(t for t in texts if isinstance(t, str))
    found: set[str] = set()
    if _PERCENT_CHANGE.search(text):
        found.add("percent_change")
    rest = _PERCENT_CHANGE.sub(" ", text)
    if _CHANGE.search(rest):
        found.add("change")
    if _INDEX.search(text):
        found.add("index")
    if _RATE.search(text):
        found.add("rate")
    elif not strict and _PERCENT.search(rest) and "percent_change" not in found:
        found.add("percent_change")
    return frozenset(found) if found else frozenset({"level"})


def states_level(texts: Iterable[str]) -> bool:
    """The text asks for an amount: unit / scale / "amount" words with no percent wording."""
    text = " ; ".join(texts)
    return bool(_LEVEL_WORDS.search(text)) and not _PERCENT.search(text)


def mentions_percent(texts: Iterable[str]) -> bool:
    return bool(_PERCENT.search(" ; ".join(texts)))


def units_in(texts: Iterable[str]) -> frozenset[str]:
    """Scale and unit words ("billion", "dollar", "megawatthour", "percent") in normalised singular form."""
    text = " ; ".join(t for t in texts if isinstance(t, str))
    found = {m.group(1).lower() for m in _SCALE.finditer(text)} | {m.group(1).lower() for m in _BARE_UNIT.finditer(text)}
    if "%" in text:
        found.add("percent")
    return frozenset(found)
