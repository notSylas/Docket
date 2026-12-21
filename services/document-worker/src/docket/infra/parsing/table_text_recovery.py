"""Refile a badly read PDF table from the page's own text (``pdftotext``).

The table model sometimes fuses two printed values into one cell, slides a row's values into the next
row, or returns a table with no rows at all. Such a table reads as a perfectly ordinary and wrong one.
For a table that looks damaged, and only then, the page is read again with ``pdftotext -layout`` (the
text, one printed line per line) and ``pdftotext -bbox`` (the same words with their boxes):

* every printed line of the table is split into a label and exactly N values counted from the right,
  N being the count the table's lines agree on; a line with another count, an unreadable label or text
  that is neither a row nor a label stops the recovery;
* where the table carries line numbers on both sides, both must match and run in order;
* the two readings must agree: every line used must be a line of the layout text;
* every value-like token the parser had read must be found again, so nothing it read is lost;
* the column headings must resolve to exactly N columns (one printed heading per column); group
  headings are taken only where their printed position settles which columns they cover;
* every new cell's text must be what the PDF's text layer holds inside the cell's box.

If any of this fails the table is left exactly as the parser returned it, and the guard that refuses
damaged tables keeps refusing it. Nothing is added or re-read: the same printed words are filed again.
A table that does not look damaged is never touched. Without ``pdftotext`` nothing is recovered.
"""

from __future__ import annotations

import html
import logging
import re
import shutil
import subprocess
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median
from typing import Any

logger = logging.getLogger(__name__)

_NUM = re.compile(r"^\(?[-−–]?\$?\d[\d,]*(?:\.\d+)?\)?%?$|^[-—–]$")
_VALUE_LIKE = re.compile(r"\d[\d,]*\.\d+|\d{1,3}(?:,\d{3})+")
_INT = re.compile(r"^\d{1,3}$")
_WORD = re.compile(
    r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">(.*?)</word>')
_SAME_LINE = 0.5
_MARGIN = 3.0
_MIN_ROWS = 4
_MIN_VALUES = 2
_TIMEOUT = 60
_PAD = 1.0  # the padding `services.tables.integrity` adds around a cell's box


@dataclass
class W:
    text: str
    left: float
    top: float
    right: float
    bottom: float


@dataclass
class Recovered:
    """What a page's text says about one table, ready to become cells."""

    head: list[list[tuple[int, int, str, list[W]]]]  # per tier: (first column, last column, text, words)
    rows: list[dict] = field(default_factory=list)
    width: int = 0
    ids: bool = False
    values: int = 0


def isnum(token: str) -> bool:
    return bool(_NUM.match(token))


def _squeezed(text: str) -> str:
    return "".join(text.replace("­", "").replace("￾", "").split())


# -- reading the page ------------------------------------------------------------------------------------


def _pdftotext(path: Path | str, page: int, *mode: str) -> str | None:
    exe = shutil.which("pdftotext")
    if exe is None:
        return None
    try:
        done = subprocess.run(
            [exe, *mode, "-f", str(page), "-l", str(page), str(path), "-"],
            capture_output=True, text=True, timeout=_TIMEOUT, check=True,
        )
    except (subprocess.SubprocessError, OSError):
        return None
    return done.stdout


def page_lines(path: Path | str, page: int) -> tuple[list[list[W]], list[tuple[str, ...]]] | None:
    """Printed lines of one page as boxed words, and the layout text's lines as token tuples."""
    boxed = _pdftotext(path, page, "-bbox")
    layout = _pdftotext(path, page, "-layout")
    if boxed is None or layout is None:
        return None
    words = [
        W(html.unescape(m.group(5)), float(m.group(1)), float(m.group(2)), float(m.group(3)), float(m.group(4)))
        for m in _WORD.finditer(boxed)
    ]
    layout_lines = [tuple(line.split()) for line in layout.split("\f")[0].split("\n") if line.strip()]
    return group_lines(words), layout_lines


def group_lines(words: list[W]) -> list[list[W]]:
    if not words:
        return []
    height = median(w.bottom - w.top for w in words)
    lines: list[list[W]] = []
    centre = 0.0
    for word in sorted(words, key=lambda w: ((w.top + w.bottom) / 2, w.left)):
        middle = (word.top + word.bottom) / 2
        if lines and abs(middle - centre) < _SAME_LINE * height:
            lines[-1].append(word)
        else:
            lines.append([word])
        centre = median((w.top + w.bottom) / 2 for w in lines[-1])
    return [sorted(line, key=lambda w: w.left) for line in lines]


# -- does the parsed table look damaged ----------------------------------------------------------------


def looks_damaged(rows: list[list[str]]) -> bool:
    """True when the parsed rows show a fused cell, rows with different numbers of values, or no rows."""
    body = [r for r in rows if any(c.strip() for c in r)]
    numbers = [[c for c in r if isnum(c.strip())] for r in body]
    if not any(len(n) >= 2 for n in numbers):
        return False
    if any(len([t for t in c.split() if isnum(t)]) >= 2 and all(isnum(t) for t in c.split()) for r in body for c in r):
        return True
    counts = Counter(len(n) for n in numbers if len(n) >= 3)
    if not counts:
        return False
    usual = counts.most_common(1)[0][0]
    return sum(1 for n in numbers if 3 <= len(n) != usual) >= 1 or sum(1 for n in numbers if 0 < len(n) < 3) * 5 > len(body)


# -- reading the lines -------------------------------------------------------------------------------------


def _trail(tokens: tuple[str, ...] | list[str]) -> int:
    count = 0
    for token in reversed(tokens):
        if not isnum(token):
            break
        count += 1
    return count


def _values(tokens: list[W], count: int) -> tuple[list[W], list[W]]:
    return tokens[:-count], tokens[-count:]


def _parse_lines(lines: list[list[W]]) -> tuple[str | None, dict | None]:
    """Rows of the printed lines below the heading. Returns ``(reason, parsed)``."""
    runs = Counter(_trail([w.text for w in line]) for line in lines if _trail([w.text for w in line]) >= _MIN_VALUES)
    if not runs:
        return "no line holds values", None
    usual = runs.most_common(1)[0][0]
    firsts = [i for i, line in enumerate(lines) if _trail([w.text for w in line]) >= usual]
    # Line numbers on both sides: the first and last word of a valued line are the same small integer.
    valued = [lines[i] for i in firsts]
    both = [ln for ln in valued if _INT.match(ln[0].text) and ln[0].text == ln[-1].text and len(ln) > usual]
    ids = len(both) >= 0.9 * len(valued) and len(valued) >= _MIN_ROWS
    count = usual - 1 if ids else usual
    if count < _MIN_VALUES:
        return "too few value columns", None
    rows: list[dict] = []
    pending: dict | None = None
    first_valued = None
    for index, line in enumerate(lines):
        texts = [w.text for w in line]
        trail = _trail(texts)
        if trail >= count + (1 if ids else 0) and (ids or len(line) > count):
            if first_valued is None:
                first_valued = index
            inner = line
            left = right = None
            if ids:
                if not (_INT.match(line[0].text) and line[0].text == line[-1].text) and pending is None:
                    return "a line number is missing or differs", None
                if pending is not None:
                    if line[-1].text != pending["id"].text or not _INT.match(line[-1].text):
                        return "a wrapped label does not match its line number", None
                    left, right = pending["id"], line[-1]
                    inner = line[:-1]
                else:
                    left, right = line[0], line[-1]
                    inner = line[1:-1]
            label_words, vals = _values(inner, count)
            if pending is not None:
                label_words = pending["words"] + label_words
                pending = None
            if not label_words:
                return "a row has no label", None
            rows.append({"line": index, "id": (left, right), "label": label_words, "values": vals, "kind": "row"})
            continue
        if first_valued is None:
            continue  # heading lines
        if pending is not None:
            return "a label is not completed by the next line", None
        if any(_VALUE_LIKE.search(t) for t in texts):
            return "a line holds values that were not read as a row", None
        if ids and _INT.match(texts[0]) and len(line) > 1:
            pending = {"id": line[0], "words": line[1:]}
            continue
        rows.append({"line": index, "id": None, "label": line, "values": [], "kind": "label"})
    if pending is not None:
        return "a label is not completed by the next line", None
    data = [r for r in rows if r["kind"] == "row"]
    if len(data) < _MIN_ROWS:
        return "the table is very short", None
    if ids:
        numbers = [int(r["id"][0].text) for r in data]
        if any(b <= a for a, b in zip(numbers, numbers[1:])):
            return "the line numbers do not run in order", None
    return None, {"rows": rows, "count": count, "ids": ids, "first": first_valued}


def _phrases(line: list[W], height: float) -> list[list[W]]:
    out: list[list[W]] = []
    for word in line:
        if out and word.left - out[-1][-1].right < 0.6 * height:
            out[-1].append(word)
        else:
            out.append([word])
    return out


def _span(words: list[W]) -> tuple[float, float]:
    return min(w.left for w in words), max(w.right for w in words)


def _overlaps(box: tuple[float, float], extents: list[tuple[float, float]]) -> list[int]:
    return [i for i, (lo, hi) in enumerate(extents) if box[1] > lo and box[0] < hi]


def _gap(centre: float, extent: tuple[float, float]) -> float:
    return max(extent[0] - centre, centre - extent[1], 0.0)


def _one_each(phrases: list[list[W]], extents: list[tuple[float, float]]) -> bool:
    """Each column has the one heading whose middle is over it (or within half a column spacing of it), and
    no other column is nearer to that heading."""
    middles = [(lo + hi) / 2 for lo, hi in extents]
    pitch = (middles[-1] - middles[0]) / max(len(extents) - 1, 1)
    for i, phrase in enumerate(phrases):
        centre = (_span(phrase)[0] + _span(phrase)[1]) / 2
        gaps = [_gap(centre, e) for e in extents]
        if gaps[i] > 0.5 * pitch or any(g < gaps[i] for k, g in enumerate(gaps) if k != i):
            return False
        if gaps[i] == 0 and sum(g == 0 for g in gaps) > 1:
            return False
    return True


def _runs(centres: list[float], middles: list[float]) -> list[tuple[int, int]] | None:
    """The one split of the columns into runs, one per heading, that puts each heading over the middle of
    its run; ``None`` when no split fits well or two fit about as well."""
    from itertools import combinations

    count, k = len(middles), len(centres)
    pitch = (middles[-1] - middles[0]) / max(count - 1, 1)
    if k > count or centres != sorted(centres):
        return None
    scored = []
    for cuts in combinations(range(1, count), k - 1):
        bounds = [0, *cuts, count]
        runs = [(bounds[i], bounds[i + 1] - 1) for i in range(k)]
        cost = sum(abs(c - (middles[a] + middles[b]) / 2) for c, (a, b) in zip(centres, runs))
        scored.append((cost, runs))
    scored.sort(key=lambda item: item[0])
    best = scored[0]
    if best[0] > 0.3 * pitch * k or (len(scored) > 1 and scored[1][0] - best[0] < 0.4 * pitch):
        return None
    return best[1]


def _headings(header: list[list[W]], extents: list[tuple[float, float]], ids: bool) -> tuple[str | None, list | None, list]:
    """``(reason, tiers, leftmost words)``: per tier ``(first, last, text, words)`` over value columns."""
    count = len(extents)
    leaf = None
    for index in range(len(header) - 1, -1, -1):
        height = median(w.bottom - w.top for w in header[index])
        phrases = [p for p in _phrases(header[index], height)
                   if _span(p)[1] > extents[0][0] - 1 and _span(p)[0] < extents[-1][1] - 1]
        if len(phrases) != count:
            continue
        if _one_each(phrases, extents):
            leaf = index, phrases
            break
    if leaf is None:
        return "the column headings do not give one heading per column", None, []
    index, phrases = leaf
    marks = []
    tiers: list[list[tuple[int, int, str, list[W]]]] = []
    leaf_tier = [[i, i, " ".join(w.text for w in p), list(p)] for i, p in enumerate(phrases)]
    for above in range(index - 1, -1, -1):
        line = header[above]
        height = median(w.bottom - w.top for w in line)
        found: list[tuple[int, int, str, list[W]]] = []
        for phrase in _phrases(line, height):
            lo, hi = _span(phrase)
            if hi <= extents[0][0] - 1:
                continue
            if lo >= extents[-1][1] - 1:
                continue  # over the line numbers on the right
            text = " ".join(w.text for w in phrase)
            if len(text) <= 1 and text.isalpha():
                gaps = [_gap((lo + hi) / 2, e) for e in extents]
                nearest = gaps.index(min(gaps))
                leaf_tier[nearest][2] += " " + text
                leaf_tier[nearest][3] += phrase
                continue
            found.append((0, 0, text, list(phrase)))
        if not found:
            continue
        if len(found) == 1:
            found = [(0, count - 1, found[0][2], found[0][3])]
        else:
            runs = _runs([(_span(f[3])[0] + _span(f[3])[1]) / 2 for f in found],
                         [(_span(p)[0] + _span(p)[1]) / 2 for p in phrases])
            if runs is None:
                return "group headings do not settle which columns they cover", None, []
            found = [(first, last, f[2], f[3]) for (first, last), f in zip(runs, found)]
        tiers.append(found)
    tiers.reverse()
    tiers.append([tuple(t) for t in leaf_tier])
    return None, tiers, [w for w in header[index] if w.right <= extents[0][0] - 1]


# -- the table ---------------------------------------------------------------------------------------------


def recover(lines: list[list[W]], layout: list[tuple[str, ...]], box: tuple[float, float, float, float],
            parsed_numbers: Counter) -> tuple[str | None, Recovered | None]:
    """Rows and headings of the table whose box is ``box`` (left, top, right, bottom) from the page's lines."""
    left, top, right, bottom = box
    inside = [
        ln for ln in lines
        if top - _MARGIN <= median((w.top + w.bottom) / 2 for w in ln) <= bottom + _MARGIN
        and all(w.right >= left - _MARGIN for w in ln)
    ]
    if not inside:
        return "no text inside the table's box", None
    reason, parsed = _parse_lines(inside)
    if parsed is None:
        return reason, None
    rows, count, ids = parsed["rows"], parsed["count"], parsed["ids"]
    # The page read a second way: each line's numbers (a footnote mark can be set apart in one reading and
    # joined to its word in the other, so only numbers are compared) must be a line of the layout text.
    available = Counter(tuple(t for t in line if isnum(t)) for line in layout)
    for line in inside[parsed["first"]:]:
        key = tuple(w.text for w in line if isnum(w.text))
        if key and available[key] <= 0:
            return "the two readings of the page disagree about a line", None
        available[key] -= 1
    data = [r for r in rows if r["kind"] == "row"]
    extents = []
    for column in range(count):
        extents.append((min(r["values"][column].left for r in data), max(r["values"][column].right for r in data)))
    if any(a[1] > b[0] for a, b in zip(extents, extents[1:])):
        return "the value columns overlap", None
    got = Counter(w.text for r in data for w in r["values"])
    got.update(w.text for r in data for w in r["label"])
    for r in rows:
        if r["kind"] == "label":
            got.update(w.text for w in r["label"])
    lost = parsed_numbers - got
    if lost:
        return f"a value the parser read is not on the page rows ({next(iter(lost))!r})", None
    reason, tiers, _left = _headings(inside[:parsed["first"]], extents, ids)
    if tiers is None:
        return reason, None
    return None, Recovered(head=tiers, rows=rows, width=count, ids=ids, values=count)


# -- building the cells -----------------------------------------------------------------------------------


def _box(words: list[W]) -> tuple[float, float, float, float]:
    """The words' box, drawn in by the padding the table checks add around a cell, so that a neighbouring
    mark a point away is not read into the cell."""
    l, t = min(w.left for w in words), min(w.top for w in words)
    r, b = max(w.right for w in words), max(w.bottom for w in words)
    return (l + _PAD if r - l > 2 * _PAD else l, t + _PAD if b - t > 2 * _PAD else t,
            r - _PAD if r - l > 2 * _PAD else r, b - _PAD if b - t > 2 * _PAD else b)


def build_cells(found: Recovered) -> tuple[list[dict], int, int]:
    """Cells as dicts (row, col, row_span, col_span, text, header, box); plus the row and column counts."""
    ids = found.ids
    first_value = 2 if ids else 1
    width = first_value + found.width + (1 if ids else 0)
    cells: list[dict] = []
    row = 0
    for tier in found.head:
        for first, last, text, words in tier:
            cells.append({"row": row, "col": first_value + first, "col_span": last - first + 1, "text": text,
                          "header": True, "box": _box(words)})
        row += 1
    for item in found.rows:
        if item["kind"] == "label":
            cells.append({"row": row, "col": 0, "col_span": 1, "text": " ".join(w.text for w in item["label"]),
                          "header": False, "box": _box(item["label"])})
            row += 1
            continue
        if ids:
            for col, word in ((0, item["id"][0]), (width - 1, item["id"][1])):
                cells.append({"row": row, "col": col, "col_span": 1, "text": word.text, "header": False,
                              "box": _box([word])})
        cells.append({"row": row, "col": first_value - 1, "col_span": 1,
                      "text": " ".join(w.text for w in item["label"]), "header": False, "box": _box(item["label"])})
        for index, word in enumerate(item["values"]):
            cells.append({"row": row, "col": first_value + index, "col_span": 1, "text": word.text,
                          "header": False, "box": _box([word])})
        row += 1
    return cells, row, width


# -- applying it to a Docling document -----------------------------------------------------------------


def _grid_rows(table: Any) -> list[list[str]]:
    rows: dict[int, list[str]] = {}
    for cell in table.data.table_cells:
        row = rows.setdefault(cell.start_row_offset_idx, [""] * table.data.num_cols)
        if cell.start_col_offset_idx < table.data.num_cols:
            row[cell.start_col_offset_idx] = f"{row[cell.start_col_offset_idx]} {cell.text}".strip()
    return [rows[i] for i in sorted(rows)]


def recover_damaged_tables(document: Any, path: Path | str) -> int:
    """Refile the damaged tables of ``document`` (parsed from the PDF at ``path``); returns how many changed.
    Never raises: any doubt keeps the parse."""
    tables = getattr(document, "tables", None)
    if not tables or shutil.which("pdftotext") is None:
        return 0
    try:
        import pypdfium2 as pdfium

        pdf = pdfium.PdfDocument(str(path))
    except Exception:  # noqa: BLE001
        return 0
    changed = 0
    cache: dict[int, Any] = {}
    try:
        for table in tables:
            try:
                changed += _recover_one(document, table, pdf, path, cache)
            except Exception:  # noqa: BLE001 -- the parsed table is still usable
                logger.warning("a table was not recovered from the page text", exc_info=True)
    finally:
        pdf.close()
    return changed


def _recover_one(document: Any, table: Any, pdf: Any, path: Path | str, cache: dict) -> int:
    if len(table.prov) != 1 or table.data.num_cols < 2:
        return 0
    rows = _grid_rows(table)
    if rows and not looks_damaged(rows) and len(rows) > 1:
        return 0
    page_no = table.prov[0].page_no
    height = document.pages[page_no].size.height
    box = table.prov[0].bbox.to_top_left_origin(height)
    if page_no not in cache:
        cache[page_no] = page_lines(path, page_no)
    read = cache[page_no]
    if read is None:
        return 0
    lines, layout = read
    numbers = Counter(
        t for cell in table.data.table_cells for t in cell.text.split() if _VALUE_LIKE.search(t) and isnum(t)
    )
    reason, found = recover(lines, layout, (box.l, box.t, box.r, box.b), numbers)
    if found is None:
        logger.debug("table kept as parsed: %s", reason)
        return 0
    cells, num_rows, num_cols = build_cells(found)
    page = pdf[page_no - 1]
    try:
        if page.get_rotation() != 0:
            return 0
        textpage = page.get_textpage()
        try:
            page_height = page.get_height()
            for cell in cells:
                l, t, r, b = cell["box"]
                seen = textpage.get_text_bounded(left=l - _PAD, bottom=page_height - b - _PAD,
                                                 right=r + _PAD, top=page_height - t + _PAD)
                if _squeezed(seen) != _squeezed(cell["text"]):
                    logger.debug("table kept as parsed: the page text disagrees with %r", cell["text"])
                    return 0
        finally:
            textpage.close()
    finally:
        page.close()
    from docling_core.types.doc.base import BoundingBox, CoordOrigin

    template = table.data.table_cells[0] if table.data.table_cells else None
    if template is None:
        return 0
    new = []
    for cell in cells:
        l, t, r, b = cell["box"]
        new.append(template.model_copy(update={
            "bbox": BoundingBox(l=l, t=t, r=r, b=b, coord_origin=CoordOrigin.TOPLEFT),
            "text": cell["text"], "row_span": 1, "col_span": cell["col_span"],
            "start_row_offset_idx": cell["row"], "end_row_offset_idx": cell["row"] + 1,
            "start_col_offset_idx": cell["col"], "end_col_offset_idx": cell["col"] + cell["col_span"],
            "column_header": cell["header"], "row_header": False, "row_section": False,
        }))
    table.data.table_cells = new
    table.data.num_rows = num_rows
    table.data.num_cols = num_cols
    return 1
