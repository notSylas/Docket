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

from docket.intelligence.tables.units import cell_text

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


def month_list_incomplete(values: list[str], question: str, fiscal_start: int | None = None) -> bool:
    """A list of month rows that is not exactly the months asked for: the range stated, else the months named."""
    listed = [_NUMBER.get(v.casefold().strip().rstrip(".")) for v in values]
    if not all(listed):
        return False  # not a list of months: the ordinary grounding rules judge it
    asked = question.casefold()
    from docket.intelligence.tables.period_scope import expected_month_sets

    expressed = expected_month_sets(question, fiscal_start)
    if expressed and not _ranges(asked):
        return len(listed) != len(set(listed)) or set(listed) not in expressed
    wanted = [set(r) for r in _ranges(asked)] or [set(_months(asked))]
    if not any(wanted) or wanted == [set()]:
        wanted = _named_period_months(asked)  # no month or range named: the months of the year, quarter or half the question names
    return len(listed) != len(set(listed)) or set(listed) not in wanted


_FISCAL_WORDS = re.compile(r"\b(?:financial|fiscal|budget|accounting)\s+year\b|\bfy\s*\d")


def _named_period_months(asked: str) -> list[set[int]]:
    """The month sets that ARE the period a question names without naming a month: a calendar year ("during 2024", "for the whole
    year"), a quarter ("Q2") or a half ("first half"). A quarter or half of a FISCAL year starts where the file says it does, so
    only the whole year (twelve months, whatever the start) is accepted when the wording is fiscal. Months listed in any other
    combination are still not the period asked for."""
    named = bool(_ASKED_YEAR.search(asked)) or bool(re.search(r"\b(?:whole|full|entire)\s+year\b|\bannual(?:ly)?\b", asked)) or (
        bool(_FISCAL_WORDS.search(asked)) and not re.search(r"\b(?:half|quarter|q[1-4]|h[12])\b", asked))
    sets: list[set[int]] = [set(range(1, 13))] if named else []
    if _FISCAL_WORDS.search(asked):
        return sets
    for q in range(4):
        if re.search(rf"\bq{q + 1}\b", asked):
            sets.append({3 * q + k for k in range(1, 4)})
    if re.search(r"\b(?:first half|h1)\b", asked):
        sets.append(set(range(1, 7)))
    if re.search(r"\b(?:second half|h2)\b", asked):
        sets.append(set(range(7, 13)))
    return sets or [set()]


def row_label_grounded(value: str, question: str, siblings: tuple[str, ...] = ()) -> bool:
    """The filter value is a period row the question names in other words."""
    label, asked = value.casefold().strip(), question.casefold()
    if label.rstrip(".") in _NUMBER:
        month = _NUMBER[label.rstrip(".")]
        if month in _months(asked):
            return True
        listed = {_NUMBER.get(v.casefold().strip().rstrip(".")) for v in (value, *siblings)}
        if any(month in r and set(r) == listed for r in _ranges(asked)):
            return True  # inside a stated range, listed in full
        return not _months(asked) and not _ranges(asked) and len(siblings) + (value not in siblings) >= 2 and any(
            s and s == listed for s in _named_period_months(asked))  # every month of the year (quarter, half) the question names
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


def _stated_years(record: dict, table: dict, values: list[str]) -> set[str]:
    """The calendar years of the period rows a plan selects, from a printed fiscal or calendar span; empty when not stated."""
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


def period_years(record: dict, table: dict, values: list[str]) -> set[str]:
    """The calendar years of the period rows a plan selects; empty when the file does not establish them.

    Beyond a printed span, a year the file is named for counts when the table's own period column is complete and holds
    no other year (`coverage_year`). That covers a whole-file operation with no period filter."""
    return _stated_years(record, table, values) or coverage_year(record, table)


_QUARTER_CELL = re.compile(r"q([1-4])$")
_ISO_CELL = re.compile(r"((?:19|20)\d{2})-(\d{2})(?:-\d{2})?$")
_AGGREGATE_LABEL = re.compile(r"(?:grand\s+|sub\s*)?totals?|sum|all\b.*|overall|combined", re.I)


def _period_cell(text: str) -> tuple[str, int, int | None] | None:
    """("m"|"q", number, year or None) when the cell is exactly a month, a quarter or an ISO month."""
    value = text.casefold().strip().rstrip(".")
    if value in _NUMBER:
        return ("m", _NUMBER[value], None)
    if (q := _QUARTER_CELL.match(value)):
        return ("q", int(q[1]), None)
    if (iso := _ISO_CELL.match(value)) and 1 <= int(iso[2]) <= 12:
        return ("m", int(iso[2]), int(iso[1]))
    return None


def period_column(table: dict, ignore_totals: bool = False) -> tuple[str, set[int], set[int]] | None:
    """The one column whose every non-blank cell is a month, quarter or ISO month: `(kind, numbers present, years named)`.
    With `ignore_totals`, a printed total line of the column ("Full year 2024", "Total") is not counted against it."""
    found = []
    for column in table.get("columns", []):
        cells = [cell_text(c).strip() for row in table["rows"] for c in row["cells"] if c["column_id"] == column["id"]]
        cells = [c for c in cells if c and not (ignore_totals and _PRINTED_TOTAL_LABEL.fullmatch(c))]
        parsed = [_period_cell(c) for c in cells]
        if cells and all(parsed) and len({p[0] for p in parsed}) == 1:
            found.append((parsed[0][0], {p[1] for p in parsed}, {p[2] for p in parsed if p[2]}))
    return found[0] if len(found) == 1 else None


_PRINTED_TOTAL_LABEL = re.compile(r"(?:grand\s+|sub\s*)?totals?\b.*|(?:full|whole)[\s-]+year\b.*|year[\s-]+total|annual\s+total|all\b.*|overall|combined", re.I)


def caption_years(table: dict) -> set[str]:
    """The calendar year(s) the table's own printed caption names ("Table 1: Passengers by terminal and month, 2024 (thousand
    passengers)"), from the caption lines the caller attached as ``table["caption_lines"]``; only a line that is a numbered table
    caption counts, so a year in the title of the whole report or in a neighbouring paragraph is not read as this table's."""
    years: set[str] = set()
    for line in table.get("caption_lines") or ():
        if re.match(r"\s*table\s+[a-z]?\d", str(line), re.I) and "|" not in str(line):
            years |= set(_CALENDAR.findall(str(line)))
    return years


_SHEET_PREFIX = re.compile(r"\s*sheet:\s*(.*?)\s*\|\s*row:\s*\d+\s+(.*)", re.I)
_CAPTION_INTERVAL = re.compile(
    r"(?<![a-z])([a-z]{3,9})\.?(?:\s+((?:19|20)\d{2}))?\s*(?:to|through|until|-|\u2013|\u2014)\s*([a-z]{3,9})\.?\s+((?:19|20)\d{2})(?![\d/-])", re.I)


def caption_interval(table: dict) -> dict[int, int] | None:
    """``{month: calendar year}`` for the months the table's own numbered caption says it covers ("Table 1: Units by line,
    January to June 2025"); None when no caption states such a run of months or two captions disagree. A spreadsheet keeps the
    caption inside its row text ("Sheet: op | Row: 2 Table 1: ..."): that form is read only for the table's own sheet. The
    interval is a limit as much as a grant: a month outside it has no established year."""
    found: set[tuple[int, int]] = set()
    for line in table.get("caption_lines") or ():
        text = str(line)
        sheet = _SHEET_PREFIX.match(text)
        if sheet:
            if sheet[1].casefold() != str(table.get("sheet") or "").casefold():
                continue
            text = sheet[2]
        if not re.match(r"\s*table\s+[a-z]?\d", text, re.I) or "|" in text or re.search(r"(?<![a-z])(?:fiscal|financial|fy\s*'?\d)", text, re.I):
            continue
        for m in _CAPTION_INTERVAL.finditer(text):
            first, last = _NUMBER.get(m[1].casefold()), _NUMBER.get(m[3].casefold())
            if not first or not last:
                continue
            end = int(m[4]) * 12 + last - 1
            start = (int(m[2]) if m[2] else int(m[4])) * 12 + first - 1
            if 0 <= end - start < 12:
                found.add((start, end))
    if len(found) != 1:
        return None
    start, end = found.pop()
    return {i % 12 + 1: i // 12 for i in range(start, end + 1)}


def coverage_year(record: dict, table: dict) -> set[str]:
    """The calendar year a file named for exactly one year covers, only when the table proves it: a period column that is
    complete (twelve months or four quarters), names no other year, and no fiscal wording anywhere in the file. A year in a
    file name alone proves nothing about the rows; a fiscal or partial table gets no year from its name. A table whose own
    numbered caption names exactly one year ("... by terminal and month, 2024") gets that year in the same way, and the
    printed total line of its period column ("Full year 2024") is not a period row that spoils the column's completeness."""
    named = f"{record['identity']['file_name']} {table.get('sheet') or ''}".casefold().replace("_", " ")
    years = set(_CALENDAR.findall(named))
    caption = caption_years(table)
    if len(years) != 1 and len(caption) == 1:
        years, named = caption, " ".join(str(x) for x in table.get("caption_lines") or ()).casefold()
    if len(years) != 1 or _FISCAL.search(named) or re.search(r"(?<![a-z])(?:fiscal|fy\s*'?\d)", named):
        return set()
    column = period_column(table, ignore_totals=bool(caption))
    if column is None:
        return set()
    kind, present, named_years = column
    if not (present == set(range(1, 13)) if kind == "m" else present == {1, 2, 3, 4}) or (named_years and named_years != years):
        return set()
    text = " ".join(cell_text(c).casefold() for t in record["tables"] for r in t["rows"] for c in r["cells"])
    return set() if re.search(r"(?<![a-z])(?:fiscal|fy\s*'?\d)", text) else years


def aggregate_rows(table: dict) -> set[str]:
    """Ids of rows whose label is a printed total ("Total", "All wards"): summing them with the rows they total double counts."""
    out = set()
    for row in table["rows"]:
        label = cell_text(row["cells"][0]).strip() if row["cells"] else ""
        if label and _AGGREGATE_LABEL.fullmatch(label):
            out.add(row["id"])
    return out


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
    """(calendar year, month) of the one month or quarter row selected, for ordering two figures in time. A bare year, or a
    whole file whose year the table proves, is (year, 0)."""
    if len(values) == 1 and re.fullmatch(r"(?:19|20)\d{2}", values[0].strip()):
        return (int(values[0]), 0)
    years = period_years(record, table, values)
    if len(years) != 1:
        return None
    if not values:
        return (int(next(iter(years))), 0)
    if len(values) != 1:
        return None
    quarter = re.match(r"q([1-4])\b", values[0].casefold().strip())
    start = _fiscal_start(record)
    months = [(start - 1 + 3 * (int(quarter[1]) - 1)) % 12 + 1] if quarter and start else _months(values[0])
    return (int(next(iter(years))), months[0]) if len(months) == 1 else None


_COLUMN_PERIOD = re.compile(r"(?<![a-z0-9])(?:q([1-4])|h([12]))\s*[-/ ]?\s*((?:19|20)\d{2})(?!\d)|(?<![a-z0-9])((?:19|20)\d{2})\s*[-/ ]?\s*(?:q([1-4])|h([12]))(?![a-z0-9])", re.I)


def column_period_key(column_name: str) -> tuple[int, int] | None:
    """(year, ordinal) of a figure column headed by one quarter or half-year ("Q2 2025", "2025 / Q1", "H1 2024"), for putting two
    figures of one row in time order. The ordinal is the quarter's last month (3, 6, 9, 12) or the half's (6, 12), so quarters and
    halves of one year compare as periods; a mix of a quarter and a half cannot be told apart and gives None. A heading that is
    anything else (a bare year, a month, a name) gives None here: `period_key` handles those from row labels."""
    found = _COLUMN_PERIOD.search(" ".join(str(column_name).split()))
    if not found:
        return None
    quarter, half, year = (found[1], found[2], found[3]) if found[3] else (found[5], found[6], found[4])
    if quarter:
        return int(year), 3 * int(quarter)
    return int(year), 6 * int(half)


_ORDINAL = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4}


def column_period_conflict(column_name: str, question: str) -> str | None:
    """A column headed by one quarter or half-year ("Q2 2025", "H1 2024") that is not a period the question names: a year the
    question does not give, or a quarter/half other than the ones it names ("first and second quarters", "Q1", "H2"). None when
    the heading is no such period, or the question names nothing that could contradict it."""
    key = column_period_key(column_name)
    if key is None:
        return None
    asked = question.casefold()
    year, ordinal = key
    years = {int(y) for y in _ASKED_YEAR.findall(asked)}
    if years and year not in years:
        return f"the column {column_name!r} is of {year}, the question names {', '.join(str(y) for y in sorted(years))}"
    quarters = {int(n) for n in re.findall(r"\bq([1-4])\b", asked)} | {
        _ORDINAL[w] for w in re.findall(r"\b(first|second|third|fourth|1st|2nd|3rd|4th)\b(?=[^.?]{0,24}\bquarters?\b)", asked)}
    halves = {int(n) for n in re.findall(r"\bh([12])\b", asked)} | {
        _ORDINAL[w] for w in re.findall(r"\b(first|second)\b(?=\s+half)", asked)}
    heading = " ".join(str(column_name).split()).casefold()
    if ordinal in (3, 6, 9, 12) and re.search(r"\bq[1-4]\b", heading):
        if quarters and ordinal // 3 not in quarters:
            return f"the column {column_name!r} is not a quarter the question names"
    elif re.search(r"\bh[12]\b", heading) and halves and ordinal // 6 not in halves:
        return f"the column {column_name!r} is not a half-year the question names"
    return None


# ---- temporal binding: a plan's period value against the period the question asks for -----------------------------------
#
# One normalized form, (year, month) with either part possibly unknown, built only from what the text itself prints.
# Statuses: "exact" (the question names that month and year), "contextual" (the question names the month and one year
# elsewhere, or the file establishes the year), "ambiguous" (the month is named but no single year is established),
# "contradictory" (the question names a different period), "missing" (the question names no period at all).

_YEAR = r"((?:19|20)\d{2})"
_YEAR_NC = r"(?:19|20)\d{2}"
_VALUE_MONTH_YEAR = re.compile(rf"({_MONTH})\.?,?\s+{_YEAR}$")
_VALUE_YEAR_MONTH = re.compile(rf"{_YEAR}\s+({_MONTH})\.?$")
_VALUE_ISO = re.compile(rf"{_YEAR}-(\d{{2}})(?:-\d{{2}})?$")


def resolve_period(text: str) -> tuple[int | None, int | None] | None:
    """(year, month) of a period value printed as "2025-08", "August 2025" or "Aug 2025"; None for anything else
    (fiscal labels, relative dates and day-first numerals are never resolved here)."""
    value = text.casefold().strip()
    if (m := _VALUE_ISO.match(value)):
        return (int(m[1]), int(m[2])) if 1 <= int(m[2]) <= 12 else None
    if (m := _VALUE_MONTH_YEAR.match(value)):
        return (int(m[2]), _NUMBER[m[1]])
    if (m := _VALUE_YEAR_MONTH.match(value)):
        return (int(m[1]), _NUMBER[m[2]])
    return None


def _question_months(question: str) -> tuple[set[tuple[int, int]], set[int], set[int]]:
    """Month-and-year pairs the question names, months named without a year, and the four-digit years named."""
    asked = question.casefold()
    pairs: set[tuple[int, int]] = {(int(a), int(b)) for a, b in re.findall(rf"(?<![\d-]){_YEAR}-(\d{{2}})(?![\d-])", asked) if 1 <= int(b) <= 12}
    for month, year in re.findall(rf"(?<![a-z])({_MONTH})\.?,?\s+(?:of\s+)?{_YEAR}", asked):
        pairs.add((int(year), _NUMBER[month]))
    for year, month in re.findall(rf"(?<!\d){_YEAR}\s+({_MONTH})(?![a-z])", asked):
        pairs.add((int(year), _NUMBER[month]))
    bare = {_NUMBER[m] for m in re.findall(rf"(?<![a-z])({_MONTH})(?![a-z])(?!\.?,?\s+(?:of\s+)?{_YEAR_NC})", asked) if m != "may" or re.search(r"\bin may\b|\bof may\b|\bmay\s+(?:19|20)", asked)}
    return pairs, bare, {int(y) for y in asked_years(question)}


def bind_period(value: str, question: str, file_years: frozenset[str] = frozenset()) -> tuple[str, str]:
    """How the plan's period `value` relates to the period the question asks for: (status, reason). Only a value that
    resolves to a month is judged; anything else is `("not_a_period", "")` and the ordinary grounding rules apply."""
    resolved = resolve_period(value)
    if resolved is None or resolved[1] is None:
        return ("not_a_period", "")
    year, month = resolved
    pairs, bare, years = _question_months(question)
    label = f"{year}-{month:02d}"
    if (year, month) in pairs:
        return ("exact", "")
    if pairs or bare:
        named = {m for _, m in pairs} | bare
        if month not in named:
            return ("contradictory", f"the plan reads {label}, which is not the month the question asks for")
        same_month = {y for y, m in pairs if m == month}
        if same_month and year not in same_month:
            return ("contradictory", f"the plan reads {label}, but the question asks for {', '.join(sorted(str(y) for y in same_month))}")
        if month in bare:  # the month has no year of its own: one year must be established elsewhere
            known = years | {int(y) for y in file_years}
            if known == {year} or (len(known) == 1 and year in known):
                return ("contextual", "")
            if len(known) > 1 and year in known:
                return ("ambiguous", f"the question names the month without one year ({label} is one of several possible)")
            if not known:
                return ("ambiguous", "the question names the month but no year; say which year")
            return ("contradictory", f"the plan reads {label}, but the question's year is {', '.join(sorted(str(y) for y in known))}")
    if years:
        return ("contradictory" if year not in years else "ambiguous", f"the question names the year, not the month {label}")
    return ("missing", "the question names no period")


def _groups(question: str) -> list[set[tuple[int, int]]]:
    """Sets of (year, month) the question can name as one period: a month, a year, a quarter, a half year, a stated range."""
    asked = question.casefold()
    pairs, _, _ = _question_months(question)
    # Here a year is any four-digit year the question prints ("total over 2025"): the plan's list must still be exactly
    # that period, so reading an amount as a year can only make a list unbound, never admit a wrong one.
    years = {int(y) for y in re.findall(r"(?<![\d/-])((?:19|20)\d{2})(?![\d/-])", asked)}
    groups: list[set[tuple[int, int]]] = [{p} for p in pairs]
    for year in years:
        groups.append({(year, m) for m in range(1, 13)})
        for q in range(4):
            if re.search(rf"\bq{q + 1}\b", asked):
                groups.append({(year, 3 * q + k) for k in range(1, 4)})
        if re.search(r"\b(?:first half|h1)\b", asked):
            groups.append({(year, m) for m in range(1, 7)})
        if re.search(r"\b(?:second half|h2)\b", asked):
            groups.append({(year, m) for m in range(7, 13)})
        for run in _ranges(asked):
            groups.append({(year, m) for m in run} if len(years) == 1 else set())
    if len(pairs) > 1:
        groups.append(set(pairs))
    return [g for g in groups if g]


def list_bound(values: list[str], question: str) -> bool:
    """A list of period values (`in`) that is exactly one period the question names, such as every month of a named year.
    A partial list, a wrong year or an extra month is not bound."""
    resolved = [resolve_period(v) for v in values]
    if len(values) < 2 or not all(r and r[0] and r[1] for r in resolved):
        return False
    listed = {r for r in resolved if r}
    return len(listed) == len(values) and any(listed == g for g in _groups(question))


_DIRECTION_CUE = re.compile(r"\bfrom\b.+\bto\b|\bbetween\b.+\band\b")  # the first period named is the base


def _label_position(question: str, key: tuple[int, int]) -> int:
    asked = question.casefold()
    year, month = key
    if month == 0:
        return asked.find(str(year))
    names = [n for n, m in _NUMBER.items() if m == month]
    spots = [i for n in names for i in [asked.find(f"{n} {year}"), asked.find(f"{n}. {year}"), asked.find(f"{year}-{month:02d}")] if i >= 0]
    return min(spots) if spots else -1


def baseline_index(question: str, keys: list[tuple[int, int]]) -> int:
    """Which of two parts (by index) is the base of a change. The user's own order when the question states a direction
    ("from 2024 to 2023", "between ... and ..."), else the earlier period."""
    positions = [_label_position(question, k) for k in keys]
    if _DIRECTION_CUE.search(question.casefold()) and min(positions) >= 0 and positions[0] != positions[1]:
        return 0 if positions[0] < positions[1] else 1
    return 0 if keys[0] <= keys[1] else 1


def fiscal_start_of(record) -> int | None:
    """The record's stated fiscal-year start month, or None (never raises: no calendar is the safe reading)."""
    try:
        return _fiscal_start(record) if record else None
    except Exception:  # noqa: BLE001
        return None
