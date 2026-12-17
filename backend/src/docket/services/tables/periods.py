"""Opt-in period binding for the table checks (`table_period_binding`), from printed text only.

Three rules, two of which make the checks stricter:
- a month, month range or quarter subtotal row is the one the question names even when abbreviated differently
  ("Jun" for "June", "TOTAL (Apr-Sep)" for "April to September");
- in a table of a named fiscal year ("FY2025-26") whose workbook prints the fiscal year's span ("April to March"),
  each month has one calendar year, and the question's year must be it;
- a budget or forecast table never answers a question about actuals, and the reverse; a currency suffix in a heading
  ("Total (INR)") does not stop another table from being a rival.
"""

from __future__ import annotations

import re
from pathlib import Path

from docket.services.tables.units import cell_text

_NAMES = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")
_NUMBER = {form: n for n, name in enumerate(_NAMES, 1) for form in (name, name[:3])} | {"sept": 9}
_MONTH = r"(?:" + "|".join(sorted(_NUMBER, key=len, reverse=True)) + r")"
_SPAN = re.compile(rf"(?<![a-z])({_MONTH})\.?\s*(?:to|-|–|—|through)\s*({_MONTH})(?![a-z])")
_RANGE = re.compile(rf"(?<![a-z])({_MONTH})\.?\s*(?:to|-|\u2013|\u2014|through|until|till)\s*({_MONTH})(?![a-z])"
                    rf"|between\s+({_MONTH})\.?(?:\s+\d{{4}})?\s+and\s+({_MONTH})(?![a-z])")
_FISCAL = re.compile(r"(?<![a-z])fy\s*((?:19|20)\d{2})\s*[-–/]\s*(\d{4}|\d{2})(?!\d)")
_CALENDAR = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
_ASKED_YEAR = re.compile(r"(?<![a-z\d/-])((?:19|20)\d{2})(?![\d/-])")
_SCENARIO = re.compile(r"(?<![a-z])(budget|forecast)(?:ed|s)?(?![a-z])")
_UNIT_SUFFIX = re.compile(r"\s*\((?:inr|usd|eur|gbp|rs\.?|₹|\$)[^)]*\)$")


def _months(text: str) -> list[int]:
    return [_NUMBER[w] for w in re.findall(r"[a-z]+", text.casefold()) if w in _NUMBER]


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", text.casefold())]


def _ranges(asked: str) -> list[list[int]]:
    """Each month range the text states, as the months it covers in order."""
    out = []
    for found in _RANGE.finditer(re.sub(r"(?<=[a-z])\s+(?:19|20)\d{2}(?=\s*(?:to|-|through|until|till))", "", asked)):
        first, last = (_NUMBER[x] for x in found.groups() if x)
        out.append([(first - 1 + i) % 12 + 1 for i in range((last - first) % 12 + 1)])
    return out


def month_list_incomplete(values: list[str], question: str) -> bool:
    """A list of month rows that is not exactly the months asked for: the range stated, else the months named."""
    listed = [_NUMBER.get(v.casefold().strip().rstrip(".")) for v in values]
    if not all(listed):
        return False  # not a list of months: the ordinary grounding rules judge it
    asked = question.casefold()
    wanted = [set(r) for r in _ranges(asked)] or [set(_months(asked))]
    return len(listed) != len(set(listed)) or set(listed) not in wanted


def row_label_grounded(value: str, question: str, siblings: tuple[str, ...] = ()) -> bool:
    """The filter value is a period row the question names in other words."""
    label, asked = value.casefold().strip(), question.casefold()
    if label.rstrip(".") in _NUMBER:
        month = _NUMBER[label.rstrip(".")]
        if month in _months(asked):
            return True
        listed = {_NUMBER.get(v.casefold().strip().rstrip(".")) for v in (value, *siblings)}
        return any(month in r and set(r) == listed for r in _ranges(asked))  # inside a stated range, listed in full
    words = _words(label)
    span = _SPAN.search(label)
    if span:
        ends = (_NUMBER[span[1]], _NUMBER[span[2]])
        rest = [w for w in words if w not in _NUMBER and w != "to"]
        return any((r[0], r[-1]) == ends for r in _ranges(asked)) and set(rest) <= set(_words(asked))
    return len(words) == 2 and bool(re.fullmatch(r"q[1-4]", words[0])) and words[1] in ("subtotal", "total") and words[0] in _words(asked)


def _fiscal_start(record: dict) -> int | None:
    """The first month of the fiscal year, only where the file shows it: a printed twelve-month span, or a "Q1" row printed
    directly under its three months. Disagreement means unknown."""
    starts = set()
    for table in record["tables"]:
        labels = [cell_text(row["cells"][0]).casefold().strip() if row["cells"] else "" for row in table["rows"]]
        for i, text in enumerate(labels[3:], 3):
            three = [_NUMBER.get(x.rstrip(".")) for x in labels[i - 3:i]]
            if re.match(r"q1\b", text) and all(three) and [(m - three[0]) % 12 for m in three] == [0, 1, 2]:
                starts.add(three[0])
        for row in table["rows"]:
            for cell in row["cells"]:
                for a, b in _SPAN.findall(cell_text(cell).casefold()):
                    if _NUMBER[b] == (_NUMBER[a] - 2) % 12 + 1:
                        starts.add(_NUMBER[a])
    return starts.pop() if len(starts) == 1 else None


def period_years(record: dict, table: dict, values: list[str]) -> set[str]:
    """The calendar years of the period rows a plan selects; empty when the file does not establish them."""
    named = f"{record['identity']['file_name']} {table.get('sheet') or ''}".casefold().replace("_", " ")
    label = _FISCAL.search(named)
    start = _fiscal_start(record)
    if not label and start == 1:  # a calendar year the file says it is ("January to December"), named once ("Sales-2025")
        years = set(_CALENDAR.findall(named))
        return years if len(years) == 1 and values else set()
    if not label or not start:
        return set()
    # Both ends are source claims. Never infer calendar years from a malformed,
    # internally inconsistent, or conflicting fiscal label.
    expected_end = int(label[1]) + (start != 1)
    if int(label[2]) != (expected_end if len(label[2]) == 4 else expected_end % 100):
        return set()
    for other in _FISCAL.finditer(named):
        end = int(other[1]) + (start != 1)
        if int(other[1]) != int(label[1]) or int(other[2]) != (end if len(other[2]) == 4 else end % 100):
            return set()
    months = []
    for value in values:
        quarter = re.match(r"q([1-4])\b", value.casefold().strip())
        if quarter:
            first = (start - 1 + 3 * (int(quarter[1]) - 1)) % 12 + 1
            months += [first, (first + 1) % 12 + 1]
        else:
            months += _months(value)
    return {str(int(label[1]) + (month < start)) for month in months}


_NOT_A_YEAR = re.compile(r"(?:over|under|above|below|than|exceed\w*|least|most|around|about)\s+$")
_YEAR_WORDING = re.compile(r"(?<![a-z])(?:fy\s*'?\d|fiscal|financial year|(?:last|previous|prior|this|next) year)|(?<!\d)(?:19|20)\d{2}\s*[-/\u2013]\s*\d{2}")


def asked_years(question: str) -> set[str]:
    """Four-digit years the question names; a figure after "over", "than" and the like is an amount."""
    text = question.casefold()
    return {m[1] for m in _ASKED_YEAR.finditer(text) if not _NOT_A_YEAR.search(text[:m.start()])}


def year_wording(question: str) -> bool:
    """A year said some other way ("2025-26", "FY26", "last year"), which nothing here resolves."""
    return bool(_YEAR_WORDING.search(question.casefold()))


def range_stated(question: str) -> bool:
    return bool(_ranges(question.casefold()))


def is_month(value: str) -> bool:
    return value.casefold().strip().rstrip(".") in _NUMBER


def pair_conflict(question: str, record: dict, table: dict, values: list[str]) -> str:
    """"January 2026 and April 2025": each selected month must be of the year the question gives that month."""
    pairs: dict[int, set[str]] = {}
    for month, year in re.findall(rf"(?<![a-z])({_MONTH})\.?,?\s+((?:19|20)\d{{2}})", question.casefold()):
        pairs.setdefault(_NUMBER[month], set()).add(year)
    for value in values:
        if is_month(value):
            month = _NUMBER[value.casefold().strip().rstrip(".")]
            years = period_years(record, table, [value])
            if month in pairs and years and not years <= pairs[month]:
                return f"{value} {', '.join(sorted(years))}"
    return ""


def scenario(record: dict, table: dict) -> str:
    named = f"{Path(record['identity']['file_name']).stem} {table.get('sheet') or ''}".casefold().replace("_", " ")
    found = _SCENARIO.search(named)
    if found and re.search(r"(?<![a-z])actuals?(?![a-z])", named):
        return "mixed"  # "Budget vs Actual" holds both: it stays a rival and is refused to neither question
    return found[1] if found else "actual"


def scenario_conflicts(question: str, record: dict, table: dict) -> bool:
    asked = question.casefold()
    wanted = scenarios_asked(asked)
    if len(wanted) != 1:
        return False
    # a table whose own column headings carry the asked kind ("Forecast", "2026F") holds it, whatever the file is called
    printed = " ".join(str(c["name"]) for c in table.get("columns", [])).casefold()
    if wanted & scenarios_asked(printed) or ("forecast" in wanted and re.search(r"(?<!\d)(?:19|20)\d{2}f(?![a-z\d])", printed)):
        return False
    return scenario(record, table) not in (*wanted, "mixed")


_PROSE = re.compile(r"(?<![a-z])(memo|memorandum|deck|slides?|presentation|letter|email|contract|minutes)(?![a-z])")


def other_document_named(question: str, record: dict, table: dict) -> str:
    """A kind of written document the question names and this table's file is not: a table alone would answer only half."""
    mine = f"{record['identity']['file_name']} {table.get('sheet') or ''}".casefold()
    return next((w for w in _PROSE.findall(question.casefold()) if w not in mine), "")


def cited_period_conflict(question: str, records: dict[str, dict], cited_chunks: set[str]) -> str:
    """For an answer written from passages: the month and year asked, but every cited row of that month belongs to another
    year. Says nothing unless each such row's year is established by its file."""
    asked, months = asked_years(question), set(_months(question.casefold()))
    if not asked or not months:
        return ""
    found: set[str] = set()
    for record in records.values():
        for table in record["tables"]:
            for row in table["rows"]:
                if not cited_chunks & set(row["passages"]) or not row["cells"]:
                    continue
                label = cell_text(row["cells"][0]).strip()
                if _NUMBER.get(label.casefold().rstrip(".")) not in months:
                    continue
                years = period_years(record, table, [label])
                if not years:
                    return ""
                found |= years
    return f"the cited rows are from {', '.join(sorted(found))}, not {', '.join(sorted(asked))}" if found and not found & asked else ""


def heading(name: str) -> str:
    return _UNIT_SUFFIX.sub("", name)


def series(record: dict) -> str:
    """The file's name without its fiscal year and scenario word: "Revenue-FY2024-25" and "Revenue-FY2025-26-Budget" are one series."""
    stem = Path(record["identity"]["file_name"]).stem.casefold().replace("_", " ")
    stem = _CALENDAR.sub(" ", _SCENARIO.sub(" ", _FISCAL.sub(" ", stem)))
    return " ".join(re.findall(r"[a-z]+|\d+", stem))


def scenarios_asked(question: str) -> set[str]:
    asked = question.casefold()
    wanted = set(_SCENARIO.findall(asked))
    return wanted | ({"actual"} if re.search(r"(?<![a-z])actuals?(?![a-z])", asked) else set())


def period_key(record: dict, table: dict, values: list[str]) -> tuple[int, int] | None:
    """(calendar year, month) of the one month or quarter row selected, for ordering two figures in time."""
    years = period_years(record, table, values)
    if len(values) != 1 or len(years) != 1:
        return None
    quarter = re.match(r"q([1-4])\b", values[0].casefold().strip())
    start = _fiscal_start(record)
    months = [(start - 1 + 3 * (int(quarter[1]) - 1)) % 12 + 1] if quarter else _months(values[0])
    return (int(years.pop()), months[0]) if len(months) == 1 else None
