"""Rebuild the rows of a PDF table from the page's own text layer.

The table model sometimes files text into the wrong cell: two printed rows are
merged into one, or a value slides into the row above or below, which reads as
a perfectly ordinary and wrong row. On a page with a text layer the printed
position of every character is known, so such a table can be filed again.

A table is changed only when all of this holds, and is otherwise left exactly
as the parser returned it:

* it sits on one unrotated page and has no merged cells;
* every printed word falls inside one column;
* the first column holds identifiers of one shape (``AB-1234``, a date), so a
  line that fills it starts a row; text that merely wraps there cannot pass for
  one;
* the line spacing shows which row every printed line belongs to: rows are
  evenly spaced, and a wrapped line sits closer to the line above it than two
  rows ever do;
* the characters on the page are exactly the characters the parser put in the
  table, and they make up exactly the same words, so nothing is added, dropped,
  joined or re-read -- only filed differently;
* most rows the parser built are reproduced exactly by one printed line.

Scanned pages have no text layer and are never changed.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from typing import Any

logger = logging.getLogger(__name__)

# Two characters belong to one printed line when their vertical centres are
# closer than this share of the typical character box height.
_SAME_LINE = 0.5
# A gap this share of the character height separates two words even without a space.
_WORD_GAP = 0.25
# Rows are evenly spaced when no line pitch exceeds the smallest by this factor.
_PITCH_SPREAD = 1.35
# A wrapped line must be this much closer to the line above than two rows are.
# Positions come from font metrics, so equal spacing repeats to a fraction of a
# percent; a cell's padding makes the gap between rows visibly larger.
_WRAP_CLEARANCE = 1.03
_MAX_HEADING_LINES = 3
# Share of the parser's rows that must be reproduced exactly by a printed line.
_AGREEING_ROWS = 0.6
_MIN_ROWS = 4
_MARGIN = 2.0


@dataclass(frozen=True)
class Glyph:
    """One printed character; coordinates from the top left of the page.
    ``spaced`` says the text layer has whitespace just before it."""

    text: str
    left: float
    top: float
    right: float
    bottom: float
    spaced: bool = False


@dataclass
class Word:
    text: str
    left: float
    top: float
    right: float
    bottom: float


def regrid_tables(document: Any, path: Path | str) -> int:
    """Refile the tables of ``document`` (parsed from the PDF at ``path``);
    returns how many tables changed. Never raises: any doubt keeps the parse."""
    tables = getattr(document, "tables", None)
    if not tables:
        return 0
    try:
        import pypdfium2 as pdfium

        pdf = pdfium.PdfDocument(str(path))
    except Exception:  # noqa: BLE001 -- the parsed tables are still usable
        logger.warning("table rows were not checked: the PDF could not be opened", exc_info=True)
        return 0
    changed = 0
    try:
        for table in tables:
            try:
                changed += _regrid_one(document, table, pdf)
            except Exception:  # noqa: BLE001
                logger.warning("a table's rows were not checked", exc_info=True)
    finally:
        pdf.close()
    return changed


def _regrid_one(document: Any, table: Any, pdf: Any) -> int:
    if len(table.prov) != 1:
        return 0
    page_no = table.prov[0].page_no
    page = pdf[page_no - 1]
    try:
        if page.get_rotation() != 0:
            return 0
        height = document.pages[page_no].size.height
        box = table.prov[0].bbox.to_top_left_origin(height)
        glyphs = _glyphs(page, height, (box.l - _MARGIN, box.t - _MARGIN, box.r + _MARGIN, box.b + _MARGIN))
    finally:
        page.close()
    return refile(table, glyphs, height)


def _glyphs(page: Any, page_height: float, box: tuple[float, float, float, float]) -> list[Glyph]:
    left, top, right, bottom = box
    textpage = page.get_textpage()
    try:
        out = []
        spaced = False
        for index in range(textpage.count_chars()):
            char = textpage.get_text_range(index, 1)
            if not char or not char.strip():
                spaced = spaced or char.isspace()
                continue
            x0, y0, x1, y1 = textpage.get_charbox(index, loose=True)
            y_top, y_bottom = page_height - y1, page_height - y0
            if left <= (x0 + x1) / 2 <= right and top <= (y_top + y_bottom) / 2 <= bottom:
                out.append(Glyph(char, x0, y_top, x1, y_bottom, spaced))
            spaced = False
        return out
    finally:
        textpage.close()


def refile(table: Any, glyphs: list[Glyph], page_height: float) -> int:
    """1 if ``table``'s cells were rebuilt from ``glyphs``, else 0."""
    cells = table.data.table_cells
    num_cols = table.data.num_cols
    if num_cols < 2 or not glyphs or not cells:
        return 0
    if any(c.row_span != 1 or c.col_span != 1 for c in cells):
        return _kept("it has merged cells")
    # Nothing added, dropped or re-read: the same characters, filed differently.
    if _characters(g.text for g in glyphs) != _characters(c.text for c in cells):
        return _kept("the page and the parser disagree about its characters")
    bounds = _column_bounds(cells, num_cols, page_height)
    if bounds is None:
        return _kept("its columns overlap or one is empty")
    lines = _lines(glyphs)
    grid: list[list[list[Word]]] = []
    for line in lines:
        row: list[list[Word]] = [[] for _ in range(num_cols)]
        for word in _words(line, bounds):
            column = _column_of(word, bounds)
            if column is None:
                return _kept("a word crosses a column boundary")
            row[column].append(word)
        grid.append(row)
    texts = [[" ".join(w.text for w in cell) for cell in row] for row in grid]

    parsed = _parsed_rows(cells, num_cols)
    headings = sorted({c.start_row_offset_idx for c in cells if c.column_header})
    if headings and headings != list(range(len(headings))):
        return _kept("headings sit between rows")
    head = len(headings)
    heading_lines = _heading_lines(texts, parsed[:head])
    if heading_lines is None:
        return _kept("the heading is not printed as parsed")
    centres = [median((g.top + g.bottom) / 2 for g in line) for line in lines]
    rows = _rows_of_lines(grid, centres, heading_lines)
    if rows is None:
        return _kept("it is not clear which row each printed line belongs to")
    if len(rows) < _MIN_ROWS:
        return _kept("the table is very short")
    if not _keyed([" ".join(word.text for word in grid[row[0]][0]) for row in rows if grid[row[0]][0]]):
        return _kept("its first column does not hold identifiers of one shape")
    heading = [_joined(grid[:heading_lines], num_cols)] if head else []
    grid = heading + [_joined([grid[i] for i in row], num_cols) for row in rows]
    texts = [[" ".join(w.text for w in cell) for cell in row] for row in grid]
    body = texts[head:]
    built = Counter(_squash(row) for row in body)
    agreeing = sum(built[_squash(row)] > 0 for row in parsed[head:])
    if agreeing < _AGREEING_ROWS * max(len(parsed) - head, 1):
        return _kept("too few parsed rows match a printed line")
    if [_squash(row) for row in texts] == [_squash(row) for row in parsed]:
        return 0
    if _tokens(value for row in texts for value in row) != _tokens(c.text for c in cells):
        return _kept("the printed words differ from the parsed words")
    _replace_cells(table, grid, head, page_height)
    return 1


def _heading_lines(texts: list[list[str]], parsed: list[list[str]]) -> int | None:
    """How many leading printed lines make up the parser's one heading row (0 if
    it has none); ``None`` if they do not spell it, or it has several rows."""
    if not parsed:
        return 0
    if len(parsed) != 1:
        return None
    wanted = _squash(parsed[0])
    for count in range(1, min(len(texts), _MAX_HEADING_LINES) + 1):
        if _squash([" ".join(line[col] for line in texts[:count]) for col in range(len(wanted))]) == wanted:
            return count
    return None


def _rows_of_lines(grid: list[list[list[Word]]], centres: list[float], first: int) -> list[list[int]] | None:
    """The printed lines of each row. A row starts where the first column is
    filled. A line with an empty first column continues the cells above it only
    if the spacing shows it: closer to the line above than any two rows are,
    and filling nothing the row's first line leaves blank."""
    rows: list[list[int]] = []
    within: list[float] = []
    between: list[float] = []
    for index in range(first, len(grid)):
        if grid[index][0]:
            if rows:
                between.append(centres[index] - centres[index - 1])
            rows.append([index])
            continue
        if not rows:  # the page starts with the rest of a row split across pages
            rows.append([index])
            continue
        if any(cell and not grid[rows[-1][0]][col] for col, cell in enumerate(grid[index])):
            return None
        within.append(centres[index] - centres[index - 1])
        rows[-1].append(index)
    if not between or min(between) <= 0 or max(between) > min(between) * _PITCH_SPREAD:
        return None
    if within and max(within) * _WRAP_CLEARANCE > min(between):
        return None
    return rows


def _keyed(firsts: list[str]) -> bool:
    """Every row's first cell is an identifier of the same shape: letters and
    digits in the same pattern, with at least one digit."""
    shapes = {re.sub(r"[^\W\d_]+", "a", re.sub(r"\d+", "9", value)) for value in firsts}
    return len(shapes) == 1 and "9" in next(iter(shapes))


def _joined(lines: list[list[list[Word]]], num_cols: int) -> list[list[Word]]:
    return [[word for line in lines for word in line[col]] for col in range(num_cols)]


def _kept(reason: str) -> int:
    logger.debug("table kept as parsed: %s", reason)
    return 0


def _characters(texts: Any) -> Counter:
    return Counter(ch for text in texts for ch in text if not ch.isspace())


def _tokens(texts: Any) -> Counter:
    return Counter(token for text in texts for token in text.split())


def _squash(row: list[str]) -> tuple[str, ...]:
    return tuple("".join(value.split()) for value in row)


def _parsed_rows(cells: list[Any], num_cols: int) -> list[list[str]]:
    rows: dict[int, list[str]] = {}
    for cell in cells:
        row = rows.setdefault(cell.start_row_offset_idx, [""] * num_cols)
        if cell.start_col_offset_idx < num_cols:
            row[cell.start_col_offset_idx] = f"{row[cell.start_col_offset_idx]} {cell.text}".strip()
    return [rows[index] for index in sorted(rows)]


def _column_bounds(cells: list[Any], num_cols: int, page_height: float) -> list[float] | None:
    """The x positions separating neighbouring columns, from where the parser's
    own cells sit; ``None`` if two columns overlap."""
    lefts: list[list[float]] = [[] for _ in range(num_cols)]
    rights: list[list[float]] = [[] for _ in range(num_cols)]
    for cell in cells:
        if cell.bbox is None or not cell.text.strip():
            continue
        box = cell.bbox.to_top_left_origin(page_height)
        lefts[cell.start_col_offset_idx].append(box.l)
        rights[cell.start_col_offset_idx].append(box.r)
    if any(not values for values in lefts):
        return None
    bounds = []
    for col in range(num_cols - 1):
        # A single misfiled cell must not move a column, so cells reaching past
        # the middle of the neighbouring column are ignored.
        inside = [r for r in rights[col] if r < median(lefts[col + 1])]
        beyond = [l for l in lefts[col + 1] if l > median(rights[col])]
        if not inside or not beyond or max(inside) >= min(beyond):
            return None
        bounds.append((max(inside) + min(beyond)) / 2)
    return bounds


def _lines(glyphs: list[Glyph]) -> list[list[Glyph]]:
    height = median(g.bottom - g.top for g in glyphs)
    lines: list[list[Glyph]] = []
    centre = 0.0
    for glyph in sorted(glyphs, key=lambda g: ((g.top + g.bottom) / 2, g.left)):
        middle = (glyph.top + glyph.bottom) / 2
        if lines and middle - centre < _SAME_LINE * height:
            lines[-1].append(glyph)
        else:
            lines.append([glyph])
        centre = median((g.top + g.bottom) / 2 for g in lines[-1])
    return [sorted(line, key=lambda g: g.left) for line in lines]


def _words(line: list[Glyph], bounds: list[float]) -> list[Word]:
    """Characters joined into words. A word ends at whitespace in the text
    layer, at a gap between boxes, or at a column boundary inside a gap. Narrow
    spaces can be smaller than any safe gap, so both signals are needed."""
    height = median(g.bottom - g.top for g in line)
    words: list[Word] = []
    for glyph in line:
        last = words[-1] if words else None
        if last is not None:
            gap = glyph.left - last.right
            parted = any(last.right <= bound <= glyph.left for bound in bounds)
            if not glyph.spaced and gap < _WORD_GAP * height and not parted:
                last.text += glyph.text
                last.right = max(last.right, glyph.right)
                last.top, last.bottom = min(last.top, glyph.top), max(last.bottom, glyph.bottom)
                continue
        words.append(Word(glyph.text, glyph.left, glyph.top, glyph.right, glyph.bottom))
    return words


def _column_of(word: Word, bounds: list[float]) -> int | None:
    """The column holding the whole word, or ``None`` if it crosses a boundary."""
    for column, bound in enumerate(bounds):
        if word.right <= bound:
            return column if column == 0 or word.left >= bounds[column - 1] else None
        if word.left < bound:
            return None
    return len(bounds)


def _replace_cells(table: Any, grid: list[list[list[Word]]], head: int, page_height: float) -> None:
    from docling_core.types.doc.base import BoundingBox, CoordOrigin

    template = table.data.table_cells[0]
    cells = []
    for row, columns in enumerate(grid):
        for col, words in enumerate(columns):
            box = None
            if words:
                box = BoundingBox(
                    l=min(w.left for w in words), t=min(w.top for w in words),
                    r=max(w.right for w in words), b=max(w.bottom for w in words),
                    coord_origin=CoordOrigin.TOPLEFT,
                )
            cells.append(template.model_copy(update={
                "bbox": box, "text": " ".join(w.text for w in words),
                "row_span": 1, "col_span": 1,
                "start_row_offset_idx": row, "end_row_offset_idx": row + 1,
                "start_col_offset_idx": col, "end_col_offset_idx": col + 1,
                "column_header": row < head, "row_header": False, "row_section": False,
            }))
    table.data.table_cells = cells
    table.data.num_rows = len(grid)
