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

from docket.infra.evidence.workbook_reader import parse_unit_text
from docket.infra.parsing.values import derive_value
from docket.services.tables.errors import Refusal

#: Cell texts that say "no value". Never read as zero.
MISSING_TEXT = frozenset({"", "-", "–", "—", "n/a", "na", "n.a.", "null", "none", "nil", "tbd", "tba", "?"})

_CODES = "USD|GBP|EUR|INR|JPY|CNY|CHF|AUD|CAD|NZD|SGD|HKD|SEK|NOK|DKK|ZAR|AED|BRL|MXN|KRW"
_SYMBOLS = {"$": "USD", "£": "GBP", "€": "EUR", "₹": "INR", "¥": "JPY/CNY"}
_CODE_RE = re.compile(rf"(?<![A-Za-z])(?:{_CODES})(?![A-Za-z])")
_CELL_CODE_RE = re.compile(rf"^(?:({_CODES})\s*(.+)|(.+?)\s*({_CODES}))$")
_SCALE_RE = re.compile(r"(?<![A-Za-z])(thousands?|millions?|billions?|lakhs?|crores?)(?![A-Za-z])", re.I)
_PAREN_RE = re.compile(r"\(([^)]*)\)")
_THOUSANDS_MARK_RE = re.compile(r"(?<!\d)(?:'000s?|000s|\(000\))(?!\d)")
_MEASURES = frozenset(
    "kg g mg t tonne tonnes lb lbs oz km m cm mm mi miles l ml kl litre litres liter liters gal "
    "h hr hrs hour hours min mins minutes sec secs seconds day days week weeks month months year years "
    "kw mw gw kwh mwh gwh megawatthours megawatthour kilowatthours kilowatthour gigawatthours gigawatthour terawatthours terawatthour kva v a °c °f c f mph kmh sqm m2 m3 ft in pcs fte".split()
)
#: Short measures that are also ordinary words or letters: only in parentheses.
_PAREN_ONLY = frozenset("g t m l h v a c f in min".split())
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


def is_missing(cell: dict | None) -> bool:
    if cell is None or cell.get("merged_into_anchor"):
        return True
    return cell.get("value_type") != "boolean" and fold(cell_text(cell)) in MISSING_TEXT


def _header_units(header: str) -> tuple[set[str], set[str], set[str], bool]:
    currencies = set(_CODE_RE.findall(header))
    currencies |= {code for symbol, code in _SYMBOLS.items() if symbol in header}
    scales = {s.lower().rstrip("s") + "s" for s in _SCALE_RE.findall(header)}
    if _THOUSANDS_MARK_RE.search(header):
        scales.add("thousands")
    measures: set[str] = set()
    inside = _PAREN_RE.findall(header)
    for part in inside:
        words, more = parse_unit_text(part)
        currencies |= words
        scales |= more
        measures |= {w for w in re.findall(r"[a-z°²³0-9]+", part.lower()) if w in _MEASURES}
    outside = _PAREN_RE.sub(" ", header).lower()
    measures |= {
        w for w in re.split(r"[^a-z°0-9]+", outside) if w in _MEASURES and w not in _PAREN_ONLY
    }
    return currencies, scales, measures, "%" in header or "percent" in header.lower()


def _format_currency(number_format: str) -> set[str]:
    text = re.sub(r"\[\$-[^\]]*\]", "", number_format)  # a locale tag, not a sign
    found = set(_CODE_RE.findall(text))
    found |= {code for symbol, code in _SYMBOLS.items() if symbol in text.replace("[$", "[")}
    return found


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
    derived = derive_value(text)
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


def read_number(
    table: dict, column: dict, row: dict, cell: dict | None, *,
    sheet_units: list[str] | None = None, qualifiers: list[dict] | None = None,
) -> Number:
    """The number in ``cell`` with its unit; raises `Refusal` for a missing,
    malformed or self-contradicting value."""
    where = f"{column['name']} in {describe_row(row)}"
    if is_missing(cell):
        raise Refusal(
            "missing_values", f"{where} has no value (it is not treated as zero)", row_ids=[row["id"]]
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
        stated_currency, stated_scale = parse_unit_text(" ".join(sheet_units))
        if not percent and not measures:
            currencies = currencies or stated_currency
            scales = scales or stated_scale
            # the measure a sheet prints in parentheses above its headings: "(Thousand Megawatthours)"
            printed = " ".join(_PAREN_RE.findall(" ".join(sheet_units))).lower()
            measures = {w for w in re.findall(r"[a-z°²³0-9]+", printed) if w in _MEASURES}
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
