"""What a parsed document says about a table outside the table itself (INT-03).

Two pure, model-free mechanisms for tables a layout parser returns (PDF, DOCX):

1. **Header recovery by type contrast.** A parser sometimes flags no column headers, so the real header row
   arrives as the first data row under placeholder names. `infer_header_row` promotes that row to the header ONLY on
   structural evidence: every cell below the label column is non-empty text, none is a number, and at least one column
   below is predominantly numeric. It never reads wording. Ambiguous shapes (a numeric first row, a table of text only,
   a second header-like row, one cell repeated across the width, a missing-value marker) are left alone.

2. **Context attachment.** A unit or scale is often stated in the heading, a caption, a note or a sentence just above
   a table. `attach_context` copies the sentences that DECLARE a unit onto the table they scope, as items of
   ``table["preamble"]`` (the channel spreadsheets already use) marked ``declaration: True`` with the basis
   (``heading``, ``paragraph``, ``caption``, ``footnote``, ``note``), the source block and the page.

Inheritance boundaries (all of them are tested):

- A table reads only (a) the nearest heading before it and (b) the at most `MAX_PARAGRAPHS` blocks between that heading
  and the table. If no heading intervenes the window ends at the previous table; at the start of a document it ends at
  the start. A window never crosses another table, never crosses a heading and never reaches a different section.
- A statement binds to the FIRST table that follows it: it is not copied to the table after that.
- Only sentences that declare units count ("Amounts are in millions of yen (JPY).", "(US$ million)", "Currency: EUR").
  Other sentences of the same paragraph ("Overhead of 12% is charged ...", "net profit of US$412 million") do not.
- A declaration directly after a table (before anything else) is ambiguous: it may be that table's closing note or the
  next table's lead-in. It is attached to neither and recorded in ``table["context_ambiguities"]`` of both, unless it
  begins like a note ("Note:", "Source:", "*", "(a)"), in which case it belongs to the table above (basis ``note``).
- A parser caption or footnote attached to the table (Docling ``captions`` / ``footnotes``) binds to that table.
- Each table is marked ``context_scope: "structure"``: the table engine then reads these declarations and not the loose
  "text above the table" lines it uses for tables stored before this scoping existed.
- Declarations that disagree are all attached; `docket.intelligence.tables.units.unit_info` reports the conflict.
"""

from __future__ import annotations

import re
from typing import Any

from docket.documents.parsing.values import derive_value

#: ``header_basis`` of a table whose header row was promoted from the first parser row.
INFERRED_HEADER = "inferred_type_contrast"
#: Blocks read between the nearest heading (or table) and a table.
MAX_PARAGRAPHS = 4
_MAX_HEADER_CELL = 80
_MISSING = frozenset({"-", "–", "—", "n/a", "na", "n.a.", "nil", "none", "null", "tbd", "tba", "?", "x"})


# --- header recovery ---------------------------------------------------------------------------------------------------
def _norm(text: object) -> str:
    return " ".join(("" if text is None else str(text)).split())


def _by_column(row: dict, width: int) -> dict[int, dict]:
    held: dict[int, dict] = {}
    for cell in row["cells"]:
        for column in range(cell["column"], min(width, cell["column"] + int(cell.get("column_span", 1)))):
            held.setdefault(column, cell)
    return held


def _is_number(cell: dict | None) -> bool:
    if cell is None:
        return False
    derived = cell.get("derived") or derive_value(cell.get("joined_value", cell.get("value")))
    return bool(derived) and derived.get("type") in ("number", "date")


_YEAR_LABEL = re.compile(r"^(?:19|20)\d{2}(?:\s*[-/\u2013]\s*(?:19|20)?\d{2})?$")


def _is_year_label(cell: dict | None) -> bool:
    """A bare year or year range ("2024", "2024-25"): the way a table labels its period columns."""
    return bool(cell) and bool(_YEAR_LABEL.match(_norm(cell.get("value"))))


def _credible_year_header(cells: list[dict], body_rows: int) -> bool:
    """A year-labelled first row is read as a header only with enough rows below it to be a table (three or more) and years that
    follow one another (2023, 2024, 2025; either order) or are written as ranges; a row "Item 2024 2025" above a single data
    row stays data (the INT-03 rule: a year is a number)."""
    if body_rows < 3:
        return False
    labels = [_norm(c.get("value")) for c in cells]
    if any(not re.fullmatch(r"(?:19|20)\d{2}", t) for t in labels):
        return all(re.search(r"[-/\u2013]", t) for t in labels)  # all ranges ("2023-24"), else not a clean period header
    years = [int(t) for t in labels]
    steps = {b - a for a, b in zip(years, years[1:])}
    return steps in ({1}, {-1}) if len(years) > 1 else True


def infer_header_row(rows: list[dict], width: int) -> dict | None:
    """The header ``{"names": [...], "numeric_columns": [...]}`` the first of ``rows`` carries, or ``None`` unless the
    structure alone shows it is a header (see the module docstring). ``rows`` are structured rows, first row first."""
    if width < 2 or len(rows) < 2:
        return None
    first = _by_column(rows[0], width)
    names: list[str] = []
    for column in range(width):
        cell = first.get(column)
        text = _norm(cell.get("value") if cell else "")
        if column == 0 and not text:
            names.append("")
            continue
        if (
            not text or text.casefold() in _MISSING or len(text) > _MAX_HEADER_CELL
            or (_is_number(cell) and not (column > 0 and _is_year_label(cell)))  # INT-07: period columns labelled by year
            or int(cell.get("column_span", 1)) >= width
        ):
            return None
        names.append(text)
    shown = [n.casefold() for n in names if n]
    if len(set(shown)) != len(shown):
        return None  # one cell repeated across the width is a title, not column names
    second = rows[1]
    filled = [c for c in second["cells"] if _norm(c.get("value"))]
    if len(rows) >= 3 and len(filled) >= 2 and not any(_is_number(c) for c in filled):
        return None  # a second heading-like row: a multi-row header is not read
    labelled = [first.get(c) for c in range(1, width) if _is_year_label(first.get(c))]
    if labelled and not _credible_year_header(labelled, len(rows) - 1):
        return None
    numeric: list[int] = []
    for column in range(width):
        cells = [_by_column(r, width).get(column) for r in rows[1:]]
        texts = [c for c in cells if c is not None and _norm(c.get("value"))]
        if _is_year_label(first.get(column)) and texts and sum(_is_year_label(c) for c in texts) * 5 >= len(texts) * 3:
            return None  # years above years: the first row is data, not a header
        if texts and sum(_is_number(c) for c in texts) * 5 >= len(texts) * 3:
            numeric.append(column)
    if not numeric:
        return None
    return {"names": names, "numeric_columns": numeric}


MAX_HEADER_BAND = 3


def infer_header_band(rows: list[dict], width: int) -> dict | None:
    """A grouped header of two or three rows that the parser did not flag, or ``None``.

    ``{"names", "paths", "rows", "numeric_columns"}`` is returned only on structure alone: the leading rows are text in every
    column (a cell spanning columns or rows covers each column it spans), the run is 2 to 3 rows long and ends at the first row
    that holds a figure, at least one band row above the last has a cell spanning some but not all columns (a group heading),
    every column's path (group above leaf, vertically merged cells counted once) is distinct, and at least one column below
    is predominantly numeric. Two plain text rows without a group heading stay data (which is the header is not stated), as
    does a run of four or more text rows, a row that does not cover every column (a section line), a missing-value marker, a
    cell as wide as the table (a title), or a header that repeats one name."""
    if width < 3 or len(rows) < 4:
        return None
    band: list[dict[int, dict]] = []
    for row in rows[: MAX_HEADER_BAND + 1]:
        held = _by_column(row, width)
        if len(held) < width:
            break
        texts = [_norm(held[c].get("value")) for c in range(width)]
        if any(
            (not text and c > 0) or text.casefold() in _MISSING or len(text) > _MAX_HEADER_CELL
            or (_is_number(held[c]) and not _is_year_label(held[c]))
            or int(held[c].get("column_span", 1)) >= width
            for c, text in enumerate(texts)
        ):
            break
        band.append(held)
    count = len(band)
    if not 2 <= count <= MAX_HEADER_BAND or len(rows) - count < 2:
        return None
    grouped = any(
        1 < int(cell.get("column_span", 1)) < width for held in band[:-1] for cell in held.values()
    )
    if not grouped:
        return None
    paths: list[list[str]] = []
    for column in range(width):
        path: list[str] = []
        for held in band:
            text = _norm(held[column].get("value"))
            if text and (not path or path[-1].casefold() != text.casefold()):
                path.append(text)
        paths.append(path)
    names = [" / ".join(p) for p in paths]
    shown = [n.casefold() for n in names if n]
    if len(set(shown)) != len(shown) or sum(1 for p in paths if p) < width - 1:
        return None
    leaf = [_norm(band[-1][c].get("value")) for c in range(width)]
    labelled = [band[-1][c] for c in range(1, width) if _is_year_label(band[-1][c])]
    if labelled and not _credible_year_header(labelled, len(rows) - count):
        return None
    numeric: list[int] = []
    for column in range(width):
        cells = [_by_column(r, width).get(column) for r in rows[count:]]
        texts = [c for c in cells if c is not None and _norm(c.get("value"))]
        if _is_year_label(band[-1][column]) and texts and sum(_is_year_label(c) for c in texts) * 5 >= len(texts) * 3:
            return None
        if texts and sum(_is_number(c) for c in texts) * 5 >= len(texts) * 3:
            numeric.append(column)
    if not numeric or not any(leaf[c] for c in numeric):
        return None
    return {"names": names, "paths": paths, "rows": count, "numeric_columns": numeric}


def promote_header(table: dict, inferred: dict, part: dict) -> None:
    """Make the first parser row (or the inferred band of rows) the table's header, keeping those rows (cells and locators) on
    ``part`` and in ``table["header_inference"]`` so nothing is lost."""
    count = int(inferred.get("rows", 1))
    popped = [table["rows"].pop(0) for _ in range(count)]
    row = popped[0]
    paths = inferred.get("paths")
    for index, (column, name) in enumerate(zip(table["columns"], inferred["names"], strict=True)):
        if name:
            column["name"], column["header_path"] = name, list(paths[index]) if paths else [name]
        column["header_provenance"] = {"basis": INFERRED_HEADER, "from_row": row["locator"].get("parser_row")}
        if count > 1:
            column["header_provenance"]["from_rows"] = [r["locator"].get("parser_row") for r in popped]
    table["header_basis"] = INFERRED_HEADER
    table["header_inference"] = {
        "basis": INFERRED_HEADER, "row": dict(row["locator"]), "cells": row["cells"],
        "numeric_columns": inferred["numeric_columns"],
        "evidence": "first row is non-numeric text in every column below the label column; "
                    "at least one column below it is predominantly numeric",
    }
    part["inferred_header"] = {"locator": dict(row["locator"]), "cells": row["cells"]}
    if count > 1:
        table["header_inference"]["rows"] = [{"locator": dict(r["locator"]), "cells": r["cells"]} for r in popped]
        table["header_inference"]["evidence"] = (
            f"the first {count} rows are text in every column, the upper row(s) hold a group heading spanning some of the columns, "
            "each column's group-and-leaf path is distinct, and at least one column below is predominantly numeric")
        part["inferred_header"]["rows"] = [{"locator": dict(r["locator"]), "cells": r["cells"]} for r in popped]


def repeats_header(table: dict, row: dict, width: int) -> bool:
    """``row`` (the first row of a continuation) is the table's inferred header printed again."""
    names = [c["name"] for c in table["columns"]]
    held = _by_column(row, width)
    shown = {i: _norm(held[i].get("value")).casefold() for i in range(width) if i in held}
    return any(n for n in names) and all(
        shown.get(i, "") == _norm(n).casefold() for i, n in enumerate(names) if n
    ) and not any(_is_number(c) for c in row["cells"])


def repeated_band(table: dict, rows: list[dict], width: int) -> int:
    """How many leading ``rows`` of a continuation are the table's inferred grouped header printed again (0 when they are not)."""
    inference = table.get("header_inference") or {}
    stored = inference.get("rows")
    if not stored or len(rows) <= len(stored) or len(table["columns"]) != width:
        return 0
    for printed, original in zip(rows, stored):
        again = _by_column(printed, width)
        was = _by_column({"cells": original["cells"]}, width)
        if len(again) < width or any(
            _norm(again[c].get("value")).casefold() != _norm(was[c].get("value")).casefold() for c in range(width)
        ):
            return 0
    return len(stored)


# --- unit declarations -------------------------------------------------------------------------------------------------
_SCALE = r"(?:thousands?|millions?|billions?|trillions?|lakhs?|crores?|'000s?|000s)"
_CURRENCY = (
    r"(?:[A-Z]{1,2}\$|\$|€|£|¥|₹|USD|GBP|EUR|JPY|INR|CNY|CHF|AUD|CAD|NZD|SGD|HKD|SEK|NOK|DKK|ZAR|AED|BRL|MXN|KRW"
    r"|dollars?|euros?|pounds?|yen|yuan|renminbi|rupees?|francs?)"
)
_FRAME_RE = re.compile(
    rf"\b(?:in|expressed in|stated in|reported in|presented in|shown in|denominated in|quoted in)\s+"
    rf"(?:[A-Za-z.]+\s+){{0,2}}?(?:{_SCALE}|{_CURRENCY})(?![A-Za-z])", re.IGNORECASE,
)
_LABEL_RE = re.compile(rf"^\s*(?:units?|currency|amounts?|figures?|values?)\s*[:\-]\s*(?=.*(?:{_SCALE}|{_CURRENCY}))", re.IGNORECASE)
_UNIT_LABEL_RE = re.compile(r"^\s*(?:units?|currency)\s*[:\-]\s*(\S.*)$", re.IGNORECASE)
_AMOUNT_RE = re.compile(rf"(?:\d[\d,.]*\s*(?:{_SCALE}|%)|(?:{_CURRENCY})\s*\d)", re.IGNORECASE)
_BRACKETS_RE = re.compile(r"[(\[]([^)\]]*)[)\]]")
_PHRASE_WORDS = frozenset(
    "in of and amounts amount figures figure values value data all are is us u s money monetary currency "
    "except per share shares unless otherwise stated noted expressed local nominal real constant "
    "usd gbp eur jpy inr cny chf aud cad nzd sgd hkd sek nok dkk zar aed brl mxn krw a c nz hk "
    "dollar dollars euro euros pound pounds yen yuan renminbi rupee rupees franc francs japanese swiss "
    "canadian australian singapore hong kong new zealand british indian chinese american".split()
)
#: Measurement words a parenthetical may state alone ("Output (tonnes)"); shared with `docket.intelligence.tables.units`.
MEASURE_WORDS = frozenset(
    "kg g mg t tonne tonnes lb lbs oz km m cm mm mi miles l ml kl litre litres liter liters gal "
    "h hr hrs hour hours min mins minutes sec secs seconds day days week weeks month months year years "
    "kw mw gw kwh mwh gwh megawatthours megawatthour kilowatthours kilowatthour gigawatthours gigawatthour terawatthours terawatthour kva v a °c °f c f mph kmh sqm m2 m3 ft in pcs fte".split()
)
#: Short measures that are also ordinary words or letters: only as a whole parenthetical.
PAREN_ONLY_MEASURES = frozenset("g t m l h v a c f in min".split())
#: "Intervals are given in operating hours.": a measure stated by an explicit stating verb, never by a bare "in" ("due in 30 days").
MEASURE_FRAME_RE = re.compile(
    r"\b(?:given|expressed|stated|measured|reported|shown|quoted|recorded)\s+in\s+((?:[A-Za-z]+\s+){0,2}?)"
    r"(" + "|".join(sorted((w for w in MEASURE_WORDS if w not in PAREN_ONLY_MEASURES and len(w) > 1), key=len, reverse=True)) + r")(?![A-Za-z0-9])",
    re.IGNORECASE,
)
# A count noun carries no entry in MEASURE_WORDS ("passengers", "visitors"): it is a unit only next to a scale
# ("(thousand passengers)"). A compound measure ("operating hours between tasks") is a measure with its qualifier.
_COUNT_SCALE_WORDS = r"(?:thousands?|millions?|billions?|trillions?|lakhs?|crores?|'000s?|000s)"
_SCALED_NOUN_RE = re.compile(rf"^\s*(?:in\s+)?{_COUNT_SCALE_WORDS}(?![A-Za-z0-9])(?:\s+of)?\s+([a-z][a-z-]*(?:\s+[a-z][a-z-]*)?)\s*$", re.IGNORECASE)
_PLURALS = frozenset("people persons staff personnel aircraft children men women".split())
_NOT_COUNTED = frozenset(
    "or and more less than per each except unless otherwise stated noted in on at to for from by as is are was the a an all "
    "dollars dollar euros euro pounds pound yen yuan rupees rupee francs franc usd gbp eur jpy inr cny chf aud cad nzd sgd "
    "hkd sek nok dkk zar aed brl mxn krw figures amounts values".split()
)
_MEASURE_MODIFIERS = "operating|calendar|working|business|running|flight|machine|engine|labour|labor|person|man|staff|metric|cumulative"


def scaled_noun(text: str) -> str | None:
    """The thing counted when the whole of ``text`` is a scale and a plural noun ("thousand passengers", "millions of
    passenger journeys"), else ``None``. A measure word ("thousand tonnes") and a currency are read elsewhere."""
    found = _SCALED_NOUN_RE.match(text or "")
    if not found:
        return None
    words = found.group(1).lower().split()
    if set(words) & (_NOT_COUNTED | MEASURE_WORDS):
        return None
    last = words[-1]
    plural = last in _PLURALS or (last.endswith("s") and not last.endswith(("ss", "us", "is")))
    return " ".join(words) if plural else None


def measure_phrase(text: str) -> str | None:
    """A qualified measure that is the whole of ``text`` ("operating hours", "operating hours between tasks",
    "hours between services"), else ``None``. A bare measure word is read elsewhere."""
    words = "|".join(sorted((w for w in MEASURE_WORDS if w not in PAREN_ONLY_MEASURES and len(w) > 1), key=len, reverse=True))
    found = re.match(
        rf"^\s*(?:in\s+)?((?:(?:{_MEASURE_MODIFIERS})\s+)*)({words})(\s+(?:between|per)\s+[a-z]+(?:\s+[a-z]+)?)?\s*$",
        text or "", re.IGNORECASE)
    if not found or not (found.group(1) or found.group(3)):
        return None
    return " ".join((found.group(1) + found.group(2)).lower().split())


_SENTENCE_RE = re.compile(r"(?<=[.!?;])\s+(?=[A-Z(\[\"'])")
_NOTE_RE = re.compile(r"^\s*(?:notes?\b|sources?\b|[*†‡¹²³]|\([a-z0-9]{1,2}\)\s|\d\)\s)", re.IGNORECASE)


def _is_unit_phrase(text: str) -> bool:
    """The whole text is nothing but a unit: "US$ million", "in thousands of dollars", "USD, millions"."""
    tokens = re.findall(r"[a-z°²³0-9]+|[$€£¥₹]", text.lower().replace("'000", "thousand"))
    if not tokens:
        return False
    if scaled_noun(text) or measure_phrase(text):
        return True  # "(thousand passengers)", "(operating hours between tasks)"
    measures = [t for t in tokens if len(t) > 1 and t in MEASURE_WORDS and (t not in PAREN_ONLY_MEASURES or len(tokens) == 1)]
    if measures and all(t in MEASURE_WORDS or t in ("in", "of", "per", "and") for t in tokens):
        return True  # "(tonnes)", "(kg per hectare)": a measure stated alone
    words = {t for t in tokens if not t.isdigit()}
    known = set(_PHRASE_WORDS) | {"thousand", "thousands", "million", "millions", "billion", "billions", "trillion",
                                   "trillions", "lakh", "lakhs", "crore", "crores", "$", "€", "£", "¥", "₹", "000", "000s"}
    if not words <= known or any(t.isdigit() and t != "000" for t in tokens):
        return False
    return bool(re.search(rf"(?:{_SCALE}|{_CURRENCY})", text, re.IGNORECASE))


def is_declaration(sentence: str) -> bool:
    """The sentence states the unit or scale of the figures it scopes, as opposed to mentioning an amount."""
    text = _norm(sentence)
    if not text or len(text) > 400:
        return False
    for inner in _BRACKETS_RE.findall(text):
        if _is_unit_phrase(inner):
            return True
    if _is_unit_phrase(text):
        return True
    if _AMOUNT_RE.search(text):
        return False  # "a net profit of US$412 million": an amount, not a declaration
    labelled = _UNIT_LABEL_RE.match(text)
    if labelled and not re.search(r"\d", labelled.group(1)) and len(labelled.group(1).split()) <= 5:
        return True  # "Unit: tonnes (t)": the label itself declares
    return bool(_FRAME_RE.search(text) or _LABEL_RE.search(text) or MEASURE_FRAME_RE.search(text))


def declared_sentences(text: str) -> list[str]:
    """The sentences of ``text`` that declare units, each whole; other sentences of the same text are dropped."""
    found = []
    for sentence in _SENTENCE_RE.split(_norm(text)):
        if is_declaration(sentence):
            found.append(sentence.strip())
    return found


# --- attaching ---------------------------------------------------------------------------------------------------------
def _page(block: dict) -> int | None:
    for where in block.get("locators") or []:
        if isinstance(where, dict) and where.get("page") is not None:
            return where["page"]
    return None


def _item(basis: str, block: dict, sentence: str, ref: str | None = None) -> dict:
    return {
        "row": None, "cells": {ref or block.get("source_ref") or "text": sentence}, "basis": basis,
        "block": ref or block.get("source_ref"), "page": _page(block), "declaration": True,
    }


def _window(blocks: list[dict], at: int, claimed: set[int]) -> tuple[dict | None, list[tuple[int, dict]], str]:
    """``(heading, [(index, block)...], bounded_by)`` for the table block at ``at``, nearest block last."""
    between: list[tuple[int, dict]] = []
    heading = None
    bounded = "start"
    for j in range(at - 1, -1, -1):
        block = blocks[j]
        if block["kind"] == "table":
            bounded = "table"
            break
        if block["kind"] == "furniture" or j in claimed:
            continue
        if block["kind"] == "heading":
            heading, bounded = block, "heading"
            break
        between.append((j, block))
    between.reverse()
    return heading, between, bounded


def attach_context(blocks: list[dict], tables: list[dict]) -> int:
    """Attach unit declarations to ``tables`` (see the module docstring); returns how many items were attached."""
    positions = [i for i, b in enumerate(blocks) if b["kind"] == "table"]
    claimed: set[int] = set()
    notes: dict[int, list[dict]] = {}
    for i in positions:  # closing notes ("Note: amounts in thousands.") belong to the table above them
        table = blocks[i]["table"]
        for j in range(i + 1, len(blocks)):
            block = blocks[j]
            if block["kind"] == "furniture":
                continue
            if block["kind"] in ("paragraph", "list_item", "footnote", "caption") and _NOTE_RE.match(block.get("text") or ""):
                claimed.add(j)
                notes.setdefault(table, []).append(block)
                continue
            break
    attached = 0
    ambiguous: dict[int, list[dict]] = {}
    for position, i in enumerate(positions):
        index = blocks[i]["table"]
        table = tables[index]
        table["context_scope"] = "structure"  # unit context comes from the blocks above, within the boundaries
        items: list[dict] = []
        for block in notes.get(index, []):
            items += [_item("note", block, s) for s in declared_sentences(block["text"])]
        for kind, held in (("caption", blocks[i].get("captions")), ("footnote", blocks[i].get("footnotes"))):
            for ref, text in held or []:
                items += [_item(kind, {"source_ref": ref, "locators": blocks[i].get("locators")}, s, ref)
                          for s in declared_sentences(text)]
        heading, between, bounded = _window(blocks, i, claimed)
        seen = {it["block"] for it in items}
        if heading is not None:
            items += [_item("heading", heading, s) for s in declared_sentences(heading.get("text") or "")
                      if heading.get("source_ref") not in seen]
        for place, (j, block) in enumerate(between[-MAX_PARAGRAPHS:]):
            sentences = declared_sentences(block.get("text") or "")
            if not sentences or block.get("source_ref") in seen:
                continue
            basis = "caption" if block.get("parser_label") == "caption" else "paragraph"
            if bounded == "table" and j == between[0][0] and basis != "caption":
                # directly after the previous table: its note or this table's lead-in, which cannot be told apart
                previous = blocks[max(k for k in positions if k < i)]["table"]
                entry = {"text": " ".join(sentences), "block": block.get("source_ref"), "page": _page(block),
                         "between_tables": [previous, index],
                         "rule": "a declaration directly after a table is attached to neither table"}
                ambiguous.setdefault(previous, []).append(entry)
                ambiguous.setdefault(index, []).append(entry)
                continue
            items += [_item(basis, block, s) for s in sentences]
        if items:
            table.setdefault("preamble", [])
            table["preamble"] = [*table["preamble"], *items]
            attached += len(items)
    for index, entries in ambiguous.items():
        tables[index]["context_ambiguities"] = list({e["block"]: e for e in entries}.values())
    return attached


def resolve_refs(document: Any, refs: Any) -> list[tuple[str, str]]:
    """``[(reference, text)]`` for parser references (a table's captions or footnotes) that resolve to text."""
    found = []
    for ref in refs or []:
        try:
            target = ref.resolve(document)
            text = getattr(target, "text", None)
        except Exception:  # noqa: BLE001 - a dangling reference is no context
            continue
        if text:
            found.append((getattr(ref, "cref", None) or getattr(target, "self_ref", ""), str(text)))
    return found
