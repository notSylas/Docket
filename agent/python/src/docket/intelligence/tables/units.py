"""Reading one cell as a number with its unit, or saying why that is not safe.

A unit is what the file states: in the cell, in the column heading, in the
spreadsheet's number format or sheet notes, or in a "Currency"/"Unit" column of
the same row. Nothing is inferred from the size of a number, and nothing is
converted.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

from docket.knowledge.evidence.workbook_reader import parse_unit_text
from docket.documents.parsing.table_context import MEASURE_FRAME_RE, MEASURE_WORDS, PAREN_ONLY_MEASURES, measure_phrase, scaled_noun
from docket.documents.parsing.values import derive_value
from docket.intelligence.tables.errors import Refusal

#: Cell texts that say "no value". Never read as zero.
MISSING_TEXT = frozenset({"", "-", "–", "—", "n/a", "na", "n.a.", "null", "none", "nil", "tbd", "tba", "?"})

_CODES = "USD|GBP|EUR|INR|JPY|CNY|CHF|AUD|CAD|NZD|SGD|HKD|SEK|NOK|DKK|ZAR|AED|BRL|MXN|KRW"
_SYMBOLS = {"$": "USD", "£": "GBP", "€": "EUR", "₹": "INR", "¥": "JPY/CNY"}
_CODE_RE = re.compile(rf"(?<![A-Za-z])(?:{_CODES})(?![A-Za-z])")
_CELL_CODE_RE = re.compile(rf"^(?:({_CODES})\s*(.+)|(.+?)\s*({_CODES}))$")
_SCALE_RE = re.compile(r"(?<![A-Za-z])(thousands?|millions?|billions?|lakhs?|crores?)(?![A-Za-z])", re.I)
_PAREN_RE = re.compile(r"\(([^)]*)\)")
# A scale abbreviated next to a currency ("$bn", "USD mn", "₹ in Cr", "£k"). Only next to a currency: alone, "m" is
# metres and "Cr" may mean credit. "M" is kept as printed, because finance files use it for both thousand and million.
_ABBREVIATED_SCALE_RE = re.compile(
    rf"(?:(?<![A-Za-z])(?:{_CODES}|Rs\.?)(?![A-Za-z])|[$£€₹¥])\s*(?:in\s+)?"
    r"(bn|mn|mm|m|k|crs?|lacs?|000s?|'000s?)(?![A-Za-z0-9])(?!\s*[&/-])", re.I)
_ABBREVIATIONS = {"bn": "billions", "mn": "millions", "mm": "millions", "k": "thousands", "cr": "crores", "crs": "crores",
                  "lac": "lakhs", "lacs": "lakhs"}


def _abbreviated_scales(text: str) -> tuple[set[str], set[str]]:
    """(scales, abbreviations read) that ``text`` prints next to a currency."""
    found = {m.group(1) for m in _ABBREVIATED_SCALE_RE.finditer(text)}
    return ({"thousands" if "000" in a else _ABBREVIATIONS.get(a.lower(), a) for a in found},
            {a.lower() for a in found})


def _unit_text(text: str) -> tuple[set[str], set[str]]:
    """`parse_unit_text`, with the abbreviated scales it does not take."""
    currencies, scales = parse_unit_text(text)
    return currencies, scales | _abbreviated_scales(text)[0]
_THOUSANDS_MARK_RE = re.compile(r"(?<!\d)(?:'000s?|000s|\(000\))(?!\d)")
_MEASURES = MEASURE_WORDS
#: Short measures that are also ordinary words or letters: only in parentheses.
_PAREN_ONLY = PAREN_ONLY_MEASURES
_PERIOD_WORDS = frozenset("year years month months week weeks day days hour hours minute minutes".split())
_UNIT_COLUMNS = frozenset(
    ("currency", "ccy", "curr", "currency code", "unit", "units", "uom", "unit of measure")
)


@dataclass(frozen=True)
class Unit:
    currency: str | None = None
    scale: str | None = None
    measure: str | None = None
    percent: bool = False

    def __str__(self) -> str:
        parts = [self.currency, self.scale, self.measure, "%" if self.percent else None]
        return " ".join(p for p in parts if p) or "no stated unit"


@dataclass(frozen=True)
class Number:
    value: Decimal
    unit: Unit


def fold(value: object) -> str:
    return " ".join(("" if value is None else str(value)).split()).casefold()


def cell_text(cell: dict | None) -> str:
    """The cell's whole original value as text ("" when there is none)."""
    if cell is None:
        return ""
    value = cell.get("joined_value", cell.get("value"))
    return "" if value is None else str(value)


_NOT_APPLICABLE = frozenset({"n/a", "na", "n.a.", "not applicable", "-", "–", "—"})
_SUPPRESSED = frozenset({"(d)", "d", "w", "x", "(x)", "(s)", "s", "*", "withheld", "suppressed", "nm", "n.m.", "(nm)"})


def missing_kind(cell: dict | None) -> str:
    """Why a cell holds no usable value, as the source states it: ``empty`` (nothing stored), ``not_applicable``,
    ``suppressed`` (a withheld-value marker) or ``unknown_marker``. A missing value is never zero; an explicit
    ``0`` is a value and is not missing."""
    if cell is None:
        return "empty"
    if cell.get("merged_into_anchor"):
        return "merged_continuation"
    text = fold(cell_text(cell))
    if text == "":
        return "empty"
    if text in _NOT_APPLICABLE:
        return "not_applicable"
    if text in _SUPPRESSED:
        return "suppressed"
    return "unknown_marker"


def is_missing(cell: dict | None) -> bool:
    if cell is None or cell.get("merged_into_anchor"):
        return True
    return cell.get("value_type") != "boolean" and fold(cell_text(cell)) in MISSING_TEXT


def measure_tokens(part: str) -> set[str]:
    """Measurement words inside ONE parenthetical. A token that is also an ordinary English word or a one-letter symbol
    ("in", "a", "m", "min") is a unit only when it is the entire parenthetical ("(in)", "(m)"), never one word of a
    phrase: "(in thousands of dollars)" states a scale and a currency, not inches. A scaled count noun ("thousand
    passengers") and a qualified measure ("operating hours between tasks") are one measure each."""
    whole_phrase = scaled_noun(part) or measure_phrase(part)
    if whole_phrase:
        return {whole_phrase}
    tokens = re.findall(r"[a-z°²³0-9]+", part.lower())
    whole = "".join(tokens)
    return {w for w in tokens if w in _MEASURES and (w not in _PAREN_ONLY or (len(tokens) == 1 and w == whole))}


_PERIOD_LABEL_END = re.compile(
    r"(?:\bq[1-4]|\bh[12]|\bfy\s*'?\d{2,4}|(?<![\d.])(?:19|20)\d{2}|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?)\s*$", re.I)


def _period_labelled(header: str) -> bool:
    """The column's own (last) heading is a period label ("Apr", "Q2", "H1", "2024", "FY2023"), under a parent that names what the
    periods are ("Month (financial year 2024/25: April 2024 to March 2025)"): the column's figures are per period, and the words
    "month"/"year" in the parent describe the columns, not the unit of the values."""
    return len(header.split()) > 1 and bool(_PERIOD_LABEL_END.search(header.strip()))


def _header_units(header: str) -> tuple[set[str], set[str], set[str], bool]:
    currencies = set(_CODE_RE.findall(header))
    currencies |= {code for symbol, code in _SYMBOLS.items() if symbol in header}
    scales = {s.lower().rstrip("s") + "s" for s in _SCALE_RE.findall(header)}
    if _THOUSANDS_MARK_RE.search(header):
        scales.add("thousands")
    measures: set[str] = set()
    inside = _PAREN_RE.findall(header)
    counted = scaled_noun(header.split(" / ")[-1])  # a heading that is itself "Thousand passengers"
    for part in inside:
        words, more = parse_unit_text(part)
        currencies |= words
        scales |= more
        measures |= measure_tokens(part)
    outside = _PAREN_RE.sub(" ", header).lower()
    words = [w for w in re.split(r"[^a-z°0-9]+", outside) if w]
    measures |= {
        w for i, w in enumerate(words)
        if w in _MEASURES and w not in _PAREN_ONLY
        # "Year 1", "Week 12", "Day 3": a numbered period is a label, not the unit of the values below it
        and not (w in _PERIOD_WORDS and any(words[j].isdigit() for j in (i - 1, i + 1) if 0 <= j < len(words)))
    }
    if _period_labelled(header):
        measures -= _PERIOD_WORDS  # a heading group that says which periods the columns are ("Month (...) / Apr") is not a unit
    if counted:
        measures.add(counted)
    abbreviated, read = _abbreviated_scales(header)
    scales |= abbreviated
    measures -= read  # the "m" of "($m)" is not metres
    return currencies, scales, measures, "%" in header or "percent" in header.lower()


def _format_currency(number_format: str) -> set[str]:
    text = re.sub(r"\[\$-[^\]]*\]", "", number_format)  # a locale tag, not a sign
    found = set(_CODE_RE.findall(text))
    found |= {code for symbol, code in _SYMBOLS.items() if symbol in text.replace("[$", "[")}
    return found


# Indian digit grouping ("12,34,567"). Ingestion keeps such a cell as its original text; it is read here, for arithmetic.
_INDIAN_GROUPED_RE = re.compile(r"(?<![\d,.])\d{1,2}(?:,\d{2})+,\d{3}(?![\d,])")


def parse_amount(text: str, *, delimiter: str | None = None) -> tuple[Decimal, str | None, bool] | None:
    """``(number, currency, percent)`` for a written value that can only mean one
    thing; ``None`` otherwise."""
    text = text.strip()
    currency = None
    coded = _CELL_CODE_RE.match(text)
    if coded:
        currency = coded.group(1) or coded.group(4)
        text = (coded.group(2) or coded.group(3)).strip()
    # In a file separated by semicolons a comma is usually the decimal mark, so
    # "1,250" or "1.250" could be read two ways.
    if delimiter == ";" and re.search(r",|\.\d{3}(?!\d)", text):
        return None
    derived = derive_value(_INDIAN_GROUPED_RE.sub(lambda m: m.group().replace(",", ""), text))
    if not derived or derived["type"] != "number":
        return None
    symbol = _SYMBOLS.get(derived.get("currency", ""))
    if symbol and currency and symbol != currency:
        return None
    return Decimal(derived["number"]), symbol or currency, bool(derived.get("percent"))


def unit_columns(table: dict, rows: list[dict]) -> list[dict]:
    """Columns that name the currency or unit of their row."""
    found = []
    for column in table["columns"]:
        if fold(column["name"]) not in _UNIT_COLUMNS:
            continue
        values = [cell_text(c) for r in rows for c in r["cells"] if c["column_id"] == column["id"]]
        # A column of quantities that happens to be called "Units" is not one.
        if not any(parse_amount(v) for v in values if v.strip()):
            found.append(column)
    return found


_UNIT_WORD_RE = re.compile(r"^\s*(?:in\s+)?(?:u\.?s\.?\s+)?(?:dollars?|euros?|pounds?|usd|eur|gbp)\s*$", re.IGNORECASE)


def heading_states_whole_units(header: str, table: dict | None = None, column: dict | None = None) -> bool:
    """The column heading itself states the unit as a word in parentheses with no scale, "Average (dollars)", AND the table
    sets it apart from its sibling columns: another column under the same parent heading ("... / Amount") states no unit of its
    own, so the sheet's note ("money amounts are in thousands of dollars") is about those, and this column's own word says it
    is in plain dollars. Without a sibling to set it apart ("Revenue (USD)" under "in thousands") the note stays in force."""
    if not any(_UNIT_WORD_RE.match(inner) for inner in _PAREN_RE.findall(header or "")):
        return False
    if table is None or column is None:
        return False
    path = list(column.get("header_path") or [])
    if len(path) < 2:
        return False
    for other in table.get("columns") or []:
        if other is column or other.get("id") == column.get("id"):
            continue
        theirs = list(other.get("header_path") or [])
        if theirs[:-1] == path[:-1] and theirs and theirs[-1] != path[-1] and not any(
                _UNIT_WORD_RE.match(inner) for inner in _PAREN_RE.findall(theirs[-1])):
            return True
    return False


_DATE_FORMS = ("%Y-%m-%d", "%Y/%m/%d", "%d %B %Y", "%d %b %Y", "%B %d, %Y", "%b %d, %Y", "%B %d %Y", "%b %d %Y", "%d %B, %Y")
_TIME_TAIL = re.compile(r"[T ]\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?\s*(?:Z|[+-]\d{2}:?\d{2}|[ap]m)?$", re.I)
_WEEKDAY = re.compile(r"^(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?,?\s+", re.I)
_NUMERIC_DATE = re.compile(r"^(\d{1,2})([/.])(\d{1,2})\2((?:19|20)\d{2})$")


def read_date(cell: dict | None):
    """The calendar date a cell prints in full (ISO "2025-03-14", "14 March 2025", "March 14, 2025", "14-Mar-2025", with an
    optional weekday or time of day), or None. A numeric form with a slash or dot ("14/03/2025") is read only when ONE of its
    parts cannot be a month (day-first or month-first is then fixed by the number itself); "03/04/2025" is ambiguous and is never
    read. A two-digit year, a month without a day or a year, and a date that does not exist (30 February) are not dates."""
    if cell is None or is_missing(cell):
        return None
    from datetime import date, datetime

    text = re.sub(r"\s+", " ", cell_text(cell)).strip().rstrip(".")
    text = _TIME_TAIL.sub("", text) if re.search(r"\d{4}", text) else text
    text = _WEEKDAY.sub("", text)
    text = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b(?: of)?", "", text)
    text = re.sub(r"\bsept\b\.?", "Sep", text, flags=re.I)
    text = re.sub(r"(?<=\d)-(?=[A-Za-z]{3,9}-\d{4}$)|(?<=[A-Za-z])-(?=\d{4}$)", " ", text)
    numeric = _NUMERIC_DATE.match(text)
    if numeric:
        a, b, year = int(numeric[1]), int(numeric[3]), int(numeric[4])
        if a > 12 and b <= 12:
            day, month = a, b
        elif b > 12 and a <= 12:
            day, month = b, a
        else:
            return None
        try:
            return date(year, month, day)
        except ValueError:
            return None
    for form in _DATE_FORMS:
        try:
            return datetime.strptime(text, form).date()
        except ValueError:
            continue
    return None


def read_number(
    table: dict, column: dict, row: dict, cell: dict | None, *,
    sheet_units: list[str] | None = None, qualifiers: list[dict] | None = None,
) -> Number:
    """The number in ``cell`` with its unit; raises `Refusal` for a missing,
    malformed or self-contradicting value."""
    where = f"{column['name']} in {describe_row(row)}"
    if is_missing(cell):
        raise Refusal(
            "missing_values", f"{where} has no value ({missing_kind(cell).replace('_', ' ')}; it is not treated as zero)",
            row_ids=[row["id"]], missing_kind=missing_kind(cell),
        )
    assert cell is not None
    kind = cell.get("value_type")
    header = " ".join(column.get("header_path") or [])
    currencies, scales, measures, percent = _header_units(header)
    if kind == "number":
        derived = cell["derived"]
        amount = Decimal(derived["number"])
        percent = percent or bool(derived.get("percent"))
        currencies |= _format_currency(cell.get("number_format", ""))
    elif kind == "text":
        parsed = parse_amount(cell_text(cell), delimiter=table.get("delimiter"))
        if parsed is None:
            raise Refusal(
                "malformed_values", f"{where} is not a number that can be read one way: {cell_text(cell)!r}",
                row_ids=[row["id"]],
            )
        amount, own, own_percent = parsed
        if own:
            currencies.add(own)
        percent = percent or own_percent
    else:
        reason = "a formula error or a formula without a saved result" if kind == "error" else f"a {kind}"
        raise Refusal("malformed_values", f"{where} is {reason}, not a number", row_ids=[row["id"]])
    if cell.get("display_scale"):
        scales.add(f"displayed in {cell['display_scale']}")
    if sheet_units:
        # A unit in the column heading or the cell wins; the sheet's own note
        # ("amounts in INR thousands") fills in what they leave out.
        stated_currency, stated_scale = _unit_text(" ".join(sheet_units))
        if not percent and not measures:
            currencies = currencies or stated_currency
            scales = scales or (set() if heading_states_whole_units(header, table, column) else stated_scale)
            # the measure a sheet prints in parentheses above its headings: "(Thousand Megawatthours)"
            measures = set().union(*(measure_tokens(part) for part in _PAREN_RE.findall(" ".join(sheet_units))), set())
    declared = declared_statements(table, column)
    if declared and not percent and not measures:
        # what the document says above the table fills in what the column heading and the cell leave out
        for label, found in (("currency", currencies), ("scale", scales)):
            stated = {v for s in declared for v in s[label]}
            if len(stated) > 1 and not found:
                raise Refusal(
                    "incompatible_units",
                    f"{where}: the document states more than one {label} for this table: {', '.join(sorted(stated))}",
                    row_ids=[row["id"]],
                )
        stated_currency = {v for s in declared for v in s["currency"]}
        stated_scale = {v for s in declared for v in s["scale"]}
        currencies = currencies or stated_currency
        scales = scales or (set() if heading_states_whole_units(header, table, column) else stated_scale)
        measures = measures or {v for s in declared for v in s["measure"]}
    for qualifier in qualifiers or []:
        value = next((c for c in row["cells"] if c["column_id"] == qualifier["id"]), None)
        if is_missing(value):
            raise Refusal(
                "incompatible_units", f"{describe_row(row)} does not state its {qualifier['name']}",
                row_ids=[row["id"]],
            )
        word = cell_text(value).strip()
        codes = set(_CODE_RE.findall(word.upper())) | parse_unit_text(word)[0]
        (currencies if codes else measures).update(codes or {word.casefold()})
    for label, found in (("currency", currencies), ("scale", scales), ("unit", measures)):
        if len(found) > 1:
            raise Refusal(
                "incompatible_units", f"{where} is given more than one {label}: {', '.join(sorted(found))}",
                row_ids=[row["id"]],
            )
    return Number(amount, Unit(
        next(iter(currencies), None), next(iter(scales), None), next(iter(measures), None), percent
    ))


_SCALE_POWERS = {"thousands": 3, "millions": 6, "billions": 9, "lakhs": 5, "crores": 7}
_SINGULAR_SCALE_RE = re.compile(r"\b(thousand|million|billion|lakh|crore)s (?=[a-z°])")
_DURATIONS = frozenset("h hr hrs hour hours min mins minute minutes sec secs second seconds day days week weeks month months year years".split())


_WRITTEN = {"kw": "kW", "mw": "MW", "gw": "GW", "kwh": "kWh", "mwh": "MWh", "gwh": "GWh"}  # units are matched in lower case


def display_unit(unit: str | None) -> str | None:
    """A unit as it is written after a figure: "thousands passengers" reads "thousand passengers"."""
    if unit is None:
        return None
    return " ".join(_WRITTEN.get(word, word) for word in _SINGULAR_SCALE_RE.sub(r"\1 ", unit).split(" "))


def quantity(value: str | None, unit: str | None, unit_info: dict | None = None) -> dict | None:
    """One figure with everything that says what it measures: dimension, unit, scale and its multiplier, the value as
    displayed, the value in base units (the displayed value times the multiplier, applied ONCE, never to the displayed
    figure) and where the source states the unit."""
    if value is None:
        return None
    words = (unit or "").split() if unit != "no stated unit" else []
    scale = next((w for w in words if w in _SCALE_POWERS), None)
    currency = next((w for w in words if re.fullmatch(_CODES, w) or w == "JPY/CNY"), None)
    measure = " ".join(w for w in words if w not in (scale, currency, "%")) or None
    dimension = ("percent" if "%" in words else "money" if currency else None if not words
                 else "duration" if measure and measure.split()[-1] in _DURATIONS else "measure" if measure else None)
    multiplier = 10 ** _SCALE_POWERS.get(scale, 0)
    return {
        "displayed_value": value, "unit": unit if words else None, "display_unit": display_unit(unit) if words else None,
        "dimension": dimension, "currency": currency, "scale": scale, "multiplier": multiplier, "measure": measure,
        "normalized_value": format(Decimal(value) * multiplier, "f"),
        "provenance": list((unit_info or {}).get("sources") or []),
    }


def describe_row(row: dict) -> str:
    where = row["locator"]
    if "sheet" in where:
        return f"sheet {where['sheet']} row {where['row']}"
    if "record" in where:
        return f"record {where['record']}"
    return f"the table row on page {where.get('page')} (row {row['index'] + 1})"


def common_unit(numbers: list[Number]) -> Unit:
    """The one unit all ``numbers`` share; refuses any difference, including a
    unit stated for some values and not for others."""
    units = list(dict.fromkeys(n.unit for n in numbers))
    if len(units) > 1:
        raise Refusal(
            "incompatible_units",
            "the values are not stated in the same unit: " + "; ".join(sorted(map(str, units))),
        )
    return units[0]


# Statement markers a financial table prints in front of a row label ("Equals: Personal saving", "Less: Personal
# outlays"). They keep their accounting meaning in the stored label and the answer; they are not words a user has
# to repeat, but two labels that differ only in the marker are different rows.
_ACCOUNTING_PREFIX = re.compile(r"^\s*(equals|equal to|plus|less|add|minus)\s*:\s*(?=\S)", re.IGNORECASE)


def accounting_prefix(text: str) -> str:
    """The folded marker a label starts with ("less"), or ""."""
    found = _ACCOUNTING_PREFIX.match(text)
    return found.group(1).casefold() if found else ""


def strip_accounting_prefix(text: str) -> str:
    return _ACCOUNTING_PREFIX.sub("", text, count=1)


def is_label_column(column: dict) -> bool:
    """The column holding row labels: the first one, unless a line-number column precedes it (``label_column``
    is set when the table was read)."""
    flag = column.get("label_column")
    return bool(flag) if flag is not None else column.get("index") == 0


# --- unit provenance (opt-in: `TableEngine(unit_provenance=True)`) ------------------------------------------------------
_SCOPES = ("cell", "row", "column", "table")  # most specific first


@dataclass(frozen=True)
class UnitInfo:
    """What the source states about the unit of one cell, where it states it, and whether the statements agree.

    ``status``: ``stated`` (at least one source statement, no disagreement), ``conflict`` (two statements of the same kind
    disagree: the unit is NOT chosen) or ``not_stated`` (nothing in the source; never inferred from the numbers)."""
    status: str
    unit: Unit | None
    sources: tuple[dict, ...]
    conflicts: tuple[str, ...] = ()

    def to_record(self) -> dict:
        return {"status": self.status, "unit": None if self.unit is None else str(self.unit),
                "sources": [dict(s) for s in self.sources], "conflicts": list(self.conflicts)}


_BRACKET_RE = re.compile(r"\[([^\]]*)\]")
_SCALE_OF_DOLLARS_RE = re.compile(r"\b(?:thousands|millions|billions|trillions) of (?:u\.?s\.? )?dollars\b", re.IGNORECASE)


def _statements(text: str, scope: str, origin: str, *, table_level: bool) -> list[dict]:
    """Unit statements one piece of source text makes: its parentheticals ("(in thousands of dollars)", "(mm)") and, for a
    column heading, the heading itself. Table-level text is read ONLY inside parentheses, and a one-letter symbol there
    is not read at all (footnote markers such as "(a)" are not units)."""
    found: list[dict] = []
    parts = _PAREN_RE.findall(text) if table_level else [text, *_PAREN_RE.findall(text)]
    if table_level:  # a unit line printed above a table: "[$ millions]", "Billions of dollars"
        parts += _BRACKET_RE.findall(text) + [m.group(0) for m in _SCALE_OF_DOLLARS_RE.finditer(text)]
    for part in parts:
        if table_level:
            currencies, scales = _unit_text(part)
            measures = {m for m in measure_tokens(part) if len(m) > 1}
            percent = False
        else:
            currencies, scales, measures, percent = _header_units(part)
        if currencies or scales or measures or percent:
            found.append({"scope": scope, "origin": origin, "text": " ".join(part.split())[:200],
                          "currency": sorted(currencies), "scale": sorted(scales), "measure": sorted(measures), "percent": percent})
    return found


_PREFIXED_DOLLARS = {"A$": "AUD", "C$": "CAD", "NZ$": "NZD", "S$": "SGD", "HK$": "HKD", "US$": "USD", "U.S.$": "USD"}
_PREFIXED_RE = re.compile(r"(?<![A-Za-z.])(A\$|C\$|NZ\$|S\$|HK\$|US\$|U\.S\.\$)")
_CURRENCY_NAMES = {
    "yen": "JPY", "yuan": "CNY", "renminbi": "CNY", "rmb": "CNY", "rupee": "INR", "rupees": "INR",
    "euro": "EUR", "euros": "EUR", "pound": "GBP", "pounds": "GBP", "sterling": "GBP",
}
_NAMED_DOLLARS = {
    "canadian": "CAD", "australian": "AUD", "singapore": "SGD", "hong kong": "HKD", "new zealand": "NZD", "us": "USD",
    "u.s.": "USD", "american": "USD",
}
_NAMED_DOLLAR_RE = re.compile(r"\b(canadian|australian|singapore|hong kong|new zealand|u\.s\.|us|american)\s+dollars?\b", re.I)


def declaration_statements(sentence: str, origin: str) -> list[dict]:
    """The unit statement a sentence already judged to be a declaration (`table_context.is_declaration`) makes: its
    currency (symbol, ISO code or name), its scale ("millions") and a measure printed in parentheses. Nothing else in the
    sentence is read (no percent from an unrelated "12%")."""
    if _NEGATED_UNIT.search(sentence):
        return []  # "Figures are NOT in thousands" states no scale: reading it as one would be the opposite of the source
    clauses = _subject_clauses(sentence)
    if len(clauses) >= 2:
        # "Prices in GBP, volumes in thousands of units": each clause is a statement about ITS subject only
        out: list[dict] = []
        for clause, nouns in clauses:
            for found in declaration_statements(clause, origin):
                out.append({**found, "applies_to": found.get("applies_to") or nouns})
        return out
    work = sentence
    codes: set[str] = set()
    for match in _PREFIXED_RE.findall(work):
        codes.add(_PREFIXED_DOLLARS[match])
    work = _PREFIXED_RE.sub(" ", work)
    for match in _NAMED_DOLLAR_RE.finditer(work):
        codes.add(_NAMED_DOLLARS[match.group(1).lower()])
    work = _NAMED_DOLLAR_RE.sub(" ", work)
    currencies, scales, _measures, _percent = _header_units(work)
    currencies = {c for c in currencies if "/" not in c} | ({c for c in currencies if "/" in c} if not codes else set())
    currencies |= codes
    for word in re.findall(r"[A-Za-z]+", work.lower()):
        if word in _CURRENCY_NAMES:
            currencies.add(_CURRENCY_NAMES[word])
    measures: set[str] = set()
    for part in _PAREN_RE.findall(work):
        measures |= {m for m in measure_tokens(part) if len(m) > 1}
    counted = re.search(r"\bin\s+(?:thousands|millions|billions|lakhs|crores)\s+of\s+([a-z-]+(?:\s+[a-z-]+)?)\s*[.;,)]?\s*$", work, re.I)
    if counted and (noun := scaled_noun(f"thousands of {counted.group(1)}")):
        measures.add(noun)
    labelled = re.match(r"^\s*units?\s*[:\-]\s*(\S.*)$", work, re.I)
    if labelled:
        measures |= {m for m in measure_tokens(labelled.group(1)) if len(m) > 1}
    for part in _PAREN_RE.findall(work):  # a clause that is nothing but the word "points" ("(points; prices in GBP thousands)")
        measures |= {_BARE_CLAUSE_MEASURES[c.strip().lower()] for c in part.split(";") if c.strip().lower() in _BARE_CLAUSE_MEASURES}
    framed = MEASURE_FRAME_RE.search(work)
    subject: list[str] = []
    if framed:  # "Intervals are given in operating hours.": the measure is about the subject it names
        measures.add(framed.group(2).lower())
        head = re.split(r"\b(?:are|is|were|was|be|being|given|expressed|stated|measured|reported|shown|quoted|recorded)\b", work[:framed.start()], maxsplit=1, flags=re.I)[0]
        subject = [w[:-1] if len(w) > 3 and w.endswith("s") else w for w in re.findall(r"[a-z]+", head.lower())
                   if w not in _QUALIFIER_STOP and w not in ("time", "times", "table", "unless", "otherwise", "noted", "note", "all")]
    percent = bool(re.search(r"\bin\s+(?:percent|%|per cent)", work, re.I))
    if not (currencies or scales or measures or percent):
        bare = _BARE_MEASURE_SENTENCE.match(work)
        if bare:
            word = bare.group(3).strip().lower()
            measure = _BARE_CLAUSE_MEASURES.get(word) or next(iter(sorted(measure_tokens(word))), None)
            if measure and len(measure) > 1:
                nouns = [w[:-1] if len(w) > 3 and w.endswith("s") else w for w in re.findall(r"[a-z]+", (bare.group(2) or "").lower())
                         if w not in _QUALIFIER_STOP and w not in ("unit", "units", "note", "table", "all")]
                return [{"scope": "table", "origin": origin, "text": " ".join(sentence.split())[:200], "currency": [], "scale": [],
                         "measure": [measure], "percent": False, **({"applies_to": nouns} if nouns else {})}]
        return []
    found = {"scope": "table", "origin": origin, "text": " ".join(sentence.split())[:200], "currency": sorted(currencies),
             "scale": sorted(scales), "measure": sorted(measures), "percent": percent}
    if subject and not (currencies or scales or percent):
        found["applies_to"] = subject
        return [found]
    qualifier = _qualified_clause(work)
    if qualifier and (currencies or scales):
        found["applies_to"] = qualifier  # "(points; prices in GBP thousands)": the money statement is about the prices only
        if measures:
            # the measure clause names no subject: it is about every column the money clause is not about, never about the prices
            found["measure"] = []
            rest = {"scope": "table", "origin": origin, "text": found["text"], "currency": [], "scale": [], "measure": sorted(measures),
                    "percent": False, "applies_except": qualifier}
            return [found, rest] if (found["currency"] or found["scale"]) else [rest]
    return [found]


_NEGATED_UNIT = re.compile(r"\b(?:not|never|no longer|isn't|aren't|other than|rather than|instead of)\b(?:\s+\w+){0,3}?\s+(?:in|as)\s+(?:(?:u\.?s\.?\s+)?dollars|euros?|pounds|thousands?|millions?|billions?|lakhs?|crores?|percent|%|\$|[\u20ac\u00a3])", re.I)
_BARE_MEASURE_SENTENCE = re.compile(r"^\s*(?:units?\s*[:\-]\s*()|(.+?)\s+(?:(?:are|is|were|was)\s+)?(?:(?:given|expressed|stated|measured|shown|reported|quoted)\s+)?in\s+)([A-Za-z\u00b0\u00b2\u00b3]+(?: [A-Za-z]+)?)\.?\s*$", re.I)
_BARE_CLAUSE_MEASURES = {"points": "points", "pts": "points"}  # only when the whole clause is that word
_CLAUSE_IN = re.compile(r"^\s*([a-z][a-z' -]*?)\s+(?:in|are in|stated in)\s+(.+?)\s*$", re.I)
_QUALIFIER_STOP = frozenset("all the any figures figure amounts amount values value data numbers number are is".split())


def _qualified_clause(text: str) -> list[str]:
    """The nouns a parenthetical unit clause is about, for a MIXED caption: "(points; prices in GBP thousands)" has two clauses, and
    the one that states the currency and scale ("prices in GBP thousands") qualifies its subject ("prices"), so it is not a statement
    about the score columns. [] when the caption has one clause, or the currency clause names no subject ("in GBP thousands",
    "all amounts in GBP thousands")."""
    for inner in _PAREN_RE.findall(text):
        clauses = [c for c in re.split(r"[;]", inner) if c.strip()]
        if len(clauses) < 2:
            continue
        for clause in clauses:
            currencies, scales = parse_unit_text(clause)
            found = _CLAUSE_IN.match(clause)
            if (currencies or scales) and found:
                nouns = [w for w in re.findall(r"[a-z]+", found.group(1).lower()) if w not in _QUALIFIER_STOP]
                if nouns:
                    return [n[:-1] if len(n) > 3 and n.endswith("s") else n for n in nouns]
    return []


def _subject_clauses(sentence: str) -> list[tuple[str, list[str]]]:
    """The top-level clauses of a declaration that each state a unit for their OWN named subject ("Prices in GBP, volumes in
    thousands of units"): ``[(clause, subject nouns)]``; [] unless two or more clauses do. A clause with no subject of its own
    ("all figures in thousands") or a single clause is not split."""
    text = re.sub(r"\([^)]*\)", lambda m: m.group(0).replace(",", "\u0001").replace(";", "\u0002"), sentence)
    parts = [p.replace("\u0001", ",").replace("\u0002", ";").strip() for p in re.split(r"[;,]|\band\b", text)]
    out = []
    for part in parts:
        if not part:
            continue
        found = _CLAUSE_IN.match(part.rstrip("."))
        if not found:
            return []
        nouns = [w[:-1] if len(w) > 3 and w.endswith("s") else w for w in re.findall(r"[a-z]+", found.group(1).lower()) if w not in _QUALIFIER_STOP]
        if not nouns:
            return []
        out.append((part, nouns))
    return out if len(out) >= 2 else []


def applies_to_column(statement: dict, column: dict | None) -> bool:
    """Whether a table-level statement may be applied to this column. A statement scoped to named subjects ("prices") is applied only
    to a column whose own heading names one of them; every other statement applies to all columns, as before."""
    scope = statement.get("applies_to") or statement.get("applies_except")
    if not scope or column is None:
        return True
    heading = " ".join([str(column.get("name") or ""), *(column.get("header_path") or [])]).lower()
    words = {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in re.findall(r"[a-z]+", heading)}
    named = any(n in words for n in scope)
    return not named if statement.get("applies_except") else named


def declared_origin(item: dict) -> str:
    """"preceding heading (#/texts/2, page 1)": where in the document a declaration came from."""
    basis = str(item.get("basis") or "text")
    where = ", ".join(x for x in (item.get("block"), f"page {item['page']}" if item.get("page") else None) if x)
    return {"heading": "preceding heading", "paragraph": "preceding paragraph", "caption": "table caption",
            "footnote": "table footnote", "note": "note below the table"}.get(basis, basis) + (f" ({where})" if where else "")


def declared_statements(table: dict, column: dict | None = None) -> list[dict]:
    """The statements made by the unit declarations a document parser attached to ``table`` (``preamble`` items marked
    ``declaration``). Spreadsheet preambles are read elsewhere and are not repeated here. With ``column``, a statement that is about
    named subjects only ("prices in GBP thousands") is left out for a column of another subject (a score, a count)."""
    found: list[dict] = []
    for item in table.get("preamble") or []:
        if isinstance(item, dict) and item.get("declaration"):
            for text in (item.get("cells") or {}).values():
                if isinstance(text, str):
                    found += declaration_statements(text, declared_origin(item))
    return [x for x in found if applies_to_column(x, column)]


# A snake_case suffix that is a unit abbreviation the plain heading reader does not take ("_pct", "_g"). It is read only
# when the same table states its other units the same way ("flipper_length_mm", "avg_stay_days"): the convention is the
# source's own evidence. A lone "report_g" in a table with no such convention stays unknown.
_SUFFIX_UNITS = {"pct": ("percent", True), "g": ("g", False)}


def _suffix_statement(table: dict, column: dict) -> list[dict]:
    name = str(column.get("name") or "")
    stem, _, tail = name.casefold().rpartition("_")
    if not stem or tail not in _SUFFIX_UNITS:
        return []
    for other in table.get("columns") or []:
        o_stem, _, o_tail = str(other.get("name") or "").casefold().rpartition("_")
        if other is column or other.get("id") == column.get("id") or not o_stem or o_tail in _SUFFIX_UNITS:
            continue
        measures = _header_units(o_tail)[2]
        if measures:
            measure, percent = _SUFFIX_UNITS[tail]
            return [{"scope": "column", "origin": f"column name suffix '_{tail}' (as in {other['name']!r})", "text": name,
                     "currency": [], "scale": [], "measure": [] if percent else [measure], "percent": percent}]
    return []


def unit_info(
    table: dict, column: dict, row: dict, cell: dict | None, *, row_lines: list[str] = (), table_lines: list[str] = (),
    qualifiers: list[dict] = (), suffix_units: bool = False,
) -> UnitInfo:
    """Unit statements for one cell from the cell itself, the row's own unit column, the column heading and the table's
    title / caption / preamble, each recorded with its original text and where it came from."""
    sources: list[dict] = []
    if cell is not None:
        for code in sorted(_format_currency(cell.get("number_format", ""))):
            sources.append({"scope": "cell", "origin": "number format", "text": cell["number_format"], "currency": [code],
                            "scale": [], "measure": [], "percent": False})
        if cell.get("display_scale"):
            sources.append({"scope": "cell", "origin": "number format", "text": cell["number_format"] if cell.get("number_format") else "",
                            "currency": [], "scale": [f"displayed in {cell['display_scale']}"], "measure": [], "percent": False})
        if cell.get("derived", {}).get("percent"):
            sources.append({"scope": "cell", "origin": "value", "text": cell_text(cell), "currency": [], "scale": [], "measure": [], "percent": True})
    for q in qualifiers:
        v = next((c for c in row["cells"] if c["column_id"] == q["id"]), None)
        if v is not None and not is_missing(v):
            word = cell_text(v).strip()
            codes = set(_CODE_RE.findall(word.upper())) | parse_unit_text(word)[0]
            sources.append({"scope": "row", "origin": f"column {q['name']}", "text": word, "currency": sorted(codes), "scale": [],
                            "measure": [] if codes else [word.casefold()], "percent": False})
    sources += _statements(" ".join(column.get("header_path") or []), "column", f"column heading {column['name']!r}", table_level=False)
    if suffix_units and not any(x["measure"] or x["percent"] for x in sources if x["scope"] == "column"):
        sources += _suffix_statement(table, column)
    for line in [*row_lines, *table_lines]:
        sources += _statements(line, "table", "sheet or table text", table_level=True)
    for item in table.get("preamble") or []:
        if isinstance(item, dict) and item.get("declaration"):
            continue  # a parser-attached declaration: read whole below, with where it came from
        for coord, text in ((item.get("cells") or {}) if isinstance(item, dict) else {}).items():
            if isinstance(text, str):
                sources += [{**s, "origin": f"sheet preamble {coord}"} for s in _statements(text, "table", "", table_level=True)]
    sources += declared_statements(table, column)
    if heading_states_whole_units(" ".join(column.get("header_path") or []), table, column):
        # the column's own unit word outranks the table-wide scale note: that note is kept out of this column's unit
        sources = [{**x, "scale": []} if x["scope"] == "table" and x["scale"] else x for x in sources]
        sources = [x for x in sources if x["currency"] or x["measure"] or x["percent"] or x["scale"]]
    # de-duplicate identical statements
    unique, seen = [], set()
    for s in sources:
        key = (s["scope"], s["text"], tuple(s["currency"]), tuple(s["scale"]), tuple(s["measure"]), s["percent"])
        if key not in seen:
            seen.add(key)
            unique.append(s)
    if not unique:
        return UnitInfo("not_stated", None, ())
    conflicts: list[str] = []
    chosen: dict[str, str | None] = {}
    for label in ("currency", "scale", "measure"):
        values = {v for s in unique for v in s[label]}
        if len(values) > 1:
            conflicts.append(f"{label}: {', '.join(sorted(values))}")
        chosen[label] = next(iter(values)) if len(values) == 1 else None
    percent = any(s["percent"] for s in unique)
    if conflicts:
        return UnitInfo("conflict", None, tuple(unique), tuple(conflicts))
    return UnitInfo("stated", Unit(chosen["currency"], chosen["scale"], chosen["measure"], percent), tuple(unique))
