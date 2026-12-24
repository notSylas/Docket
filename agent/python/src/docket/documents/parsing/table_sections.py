"""Row context for tables read from PDFs: section labels and headings that change part way down.

Two layouts that the parser reports as plain rows are read here, from the cells the table already holds:

1. A **section label**: a row whose first cell is text ending in ``:`` and whose other cells are all empty
   ("Disposable personal income:"). It stays a row, marked ``role: "section"``; the rows after it (until the
   next section label) gain ``context: {"path": [label], ...}`` so a label repeated under several sections
   ("Chained (2017) dollars") can be told apart by its parent.
2. A **repeated sub-heading**: a row whose value cells all hold the same non-numeric text, filling every
   value column (one cell spanning them, or the text repeated in each): "Percent change from month one year
   ago" under a table headed "Percent change from preceding month". It stays a row, marked
   ``role: "subheading"``; the rows after it are filed under new columns (``header_block`` 1, 2, ...) whose
   heading is the old one with its last part replaced by the new text. Each new column says which column it
   corresponds to (``block_origin``). Nothing is guessed: the reading is skipped unless the old headings have
   at least two parts, the sub-heading covers every value column exactly, and the text is not a number.

Both leave every cell value, locator and passage untouched; only row context, row role, and appended columns
are added. A table with neither layout is returned exactly as it was.
"""

from __future__ import annotations

import re

from docket.core.config import settings
from docket.documents.parsing.values import derive_value

_PERIOD_SECTION = re.compile(
    r"^(?:(?:fy|fiscal year|calendar year|cy|year|ended|quarter|q[1-4])\s*)(?:19|20)\d{2}(?:\s*(?:fy|q[1-4]|\([^)]*\)))?$", re.IGNORECASE
)


def _text(cell: dict) -> str:
    return " ".join(str(cell.get("value") or "").split())


def _filled(row: dict) -> list[dict]:
    return [c for c in row["cells"] if _text(c)]


def _is_section_label(row: dict) -> str | None:
    filled = _filled(row)
    if len(filled) != 1 or filled[0]["column"] != 0:
        return None
    text = _text(filled[0])
    if not text.endswith(":") or derive_value(text) is not None:
        return None
    return text


def _is_period_section(row: dict) -> str | None:
    """A row that is only a stated period ("FY 2023", "Fiscal Year 2024", "2025") heads the rows below it, whose own labels
    (months, "Year-to-Date") repeat under each period. Opt-in with the other heading recoveries."""
    if not getattr(settings, "heading_recovery", False):
        return None
    filled = _filled(row)
    if len(filled) != 1 or filled[0]["column"] != 0:
        return None
    text = _text(filled[0])
    return text if _PERIOD_SECTION.match(text) and not text.isdigit() else None  # a bare year is a row label, not a heading


def _is_block_heading(row: dict, line_numbered: bool) -> str | None:
    """A line-numbered table prints each block's heading alone in the first column, without a colon ("Percent
    change from preceding period in chained (2017) dollars ..."): text of several words, nothing else on the row."""
    filled = _filled(row)
    if not line_numbered or len(filled) != 1 or filled[0]["column"] != 0:
        return None
    text = _text(filled[0])
    if len(text.split()) < 3 or derive_value(text) is not None:
        return None
    return text


def _line_numbered(table: dict) -> bool:
    """The first column holds line numbers: 1, 2, 3 ... counted up by one, on at least three rows."""
    numbers = []
    for row in table["rows"]:
        first = next((_text(c) for c in row["cells"] if c["column"] == 0), "")
        if first.isdigit():
            numbers.append(int(first))
    return (
        len(numbers) >= 3 and numbers[0] <= 2 and all(b == a + 1 for a, b in zip(numbers, numbers[1:]))
        and len(table["columns"]) >= 3
    )


def _is_subheading(row: dict, width: int) -> str | None:
    """The repeated text, when every value column (1..width-1) carries it and nothing else is there."""
    values = [c for c in _filled(row) if c["column"] != 0]
    if not values or width < 3:
        return None
    texts = {_text(c) for c in values}
    if len(texts) != 1:
        return None
    text = texts.pop()
    if derive_value(text) is not None or any(c.get("derived") for c in values):
        return None
    covered: set[int] = set()
    for cell in values:
        covered.update(range(cell["column"], cell["column"] + int(cell.get("column_span", 1))))
    if covered != set(range(1, width)):
        return None
    if any(c["column"] == 0 and derive_value(_text(c)) is not None for c in _filled(row)):
        return None
    return text


def apply_sections(table: dict) -> dict[str, int]:
    """Annotate ``table`` (an extracted, not yet identified table) in place; returns what was found."""
    found = {"sections": 0, "subheadings": 0}
    columns = table["columns"]
    width = len(columns)
    if table.get("header_basis") not in ("parser_column_header", "inferred_type_contrast") or width < 2:
        return found
    line_numbered = _line_numbered(table)
    if line_numbered:
        table["columns"][1]["label_column"] = True
        table["columns"][0]["label_column"] = False
    section: dict | None = None
    block = 0
    block_columns: dict[int, int] = {0: 0}  # original column index -> column index in the current block
    for row in table["rows"]:
        parser_row = row["locator"].get("parser_row")
        label = _is_section_label(row) or _is_block_heading(row, line_numbered) or _is_period_section(row)
        if label is not None:
            row["role"] = "section"
            section = {"label": label, "row": parser_row}
            found["sections"] += 1
            continue
        text = _is_subheading(row, width)
        if text is not None:
            current = [columns[block_columns.get(i, i)] for i in range(1, width)]
            if any(len(c["header_path"]) < 2 for c in current) or all(c["header_path"][-1] == text for c in current):
                text = None  # headings too short to replace a part of, or the same heading again
        if text is not None:
            first = next((c for c in _filled(row) if c["column"] == 0), None)
            if first is not None:
                section = {"label": _text(first), "row": parser_row}
            row["role"] = "subheading"
            block += 1
            previous, block_columns = block_columns, {0: 0}
            for original in range(1, width):
                path = [*columns[previous.get(original, original)]["header_path"][:-1], text]
                columns.append({
                    "index": len(columns), "name": " / ".join(path), "header_path": path,
                    "header_block": block, "block_origin": original,
                    "header_provenance": {"basis": "inferred", "from_row": parser_row},
                })
                block_columns[original] = len(columns) - 1
            found["subheadings"] += 1
            continue
        if section is not None:
            row["context"] = {
                "path": [section["label"]], "basis": "section_label_row", "source_row": section["row"],
            }
        if block:
            row["header_block"] = block
            for cell in row["cells"]:
                if cell["column"] in block_columns and cell["column"] != 0:
                    cell["column"] = block_columns[cell["column"]]
    return found


def distinguish_repeated_headings(table: dict) -> int:
    """Two columns of one table with the same printed heading ("Item" and "Item") cannot be told apart by name. The later
    ones are named by position, "Item (column 2)"; the printed heading stays in ``printed_name``. No heading is guessed and
    no column is merged or dropped. Opt-in with the other heading recoveries. Returns how many columns were renamed."""
    if not getattr(settings, "heading_recovery", False):
        return 0
    seen: dict[str, int] = {}
    renamed = 0
    for column in table["columns"]:
        key = " ".join(str(column["name"]).split()).casefold()
        seen[key] = seen.get(key, 0) + 1
        if seen[key] > 1 and key and not key.startswith("column "):
            column["printed_name"] = column["name"]
            column["name"] = f"{' '.join(str(column['name']).split())} (column {seen[key]})"
            renamed += 1
    return renamed
