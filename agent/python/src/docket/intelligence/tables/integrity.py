"""What of a structured table can be relied on.

Three questions, all answered from the record and the original file:

- **Was this row inferred?** A PDF row that was rejoined across a page break,
  moved by a table repair, or placed under headings carried from an earlier
  page is not the same as a row read straight off the page.
- **Does the page say what the record says?** Each PDF cell used is compared
  with the PDF's own text layer inside the cell's box. A scanned page has no
  text layer, so nothing on it counts as checked.
- **Is the whole table here?** An aggregate over part of a table is wrong
  without looking wrong, so every sign of a missing part refuses it.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from statistics import median

from docket.documents import sandbox
from docket.intelligence.query import table_rows
from docket.intelligence.tables.units import cell_text, fold, is_missing

INFERRED = "inferred"
UNCHECKED = "unchecked"

_SUMMARY_RE = re.compile(
    r"^\W*(?:(?:grand|sub)[\s-]*)?(?:totals?|sum|average|subtotals?)\b|"
    r"\b(?:grand total|subtotal|sub-total|brought forward|carried forward|balance [bc]/f)\b", re.I,
)
_SUMMARY_FORMULA_RE = re.compile(r"^=\s*\+?\s*(?:SUM|SUBTOTAL|AVERAGE|AGGREGATE)\s*\(", re.I)
_BOX_PADDING = 1.0  # points
_PAGE_EDGE = 0.2  # a table this close to a page edge may continue past it
_SIDE_SLACK = 0.08  # sides this close (as a share of the width) line up


def inferred_reasons(table: dict, row: dict) -> list[str]:
    """Why this PDF row is not simply what the parser read from one page."""
    reasons = []
    if row.get("continued"):
        reasons.append("the row was rejoined across a page break")
    parts = table.get("parts")
    if not parts:
        return reasons
    part = parts[row["locator"].get("part", 0)]
    carried = part.get("header") == "carried"
    if carried:
        reasons.append("its column headings were carried over from an earlier page")
    if part.get("layout") == "repaired":
        # The headings added to a continuation shift its rows down by one.
        raw_row = row["locator"]["parser_row"] - (1 if carried else 0)
        read = sorted(
            (c["column"], c["text"]) for c in part.get("parser_cells", []) if c["row"] == raw_row
        )
        held = sorted(
            (c["column"], c["value"]) for c in row["cells"] if "merged_from_row" not in c
        )
        if read != held:
            reasons.append("its cells were rearranged by a table repair")
    return reasons


def damaged_reason(table: dict, row: dict) -> str | None:
    """The existing check for a plainly badly read PDF row, applied to the
    structured rows."""
    # Columns added for a changed heading block stand for the column they repeat.
    place = {i: c.get("block_origin", i) for i, c in enumerate(table["columns"])}
    width = len({*place.values()})

    def as_row(item: dict) -> table_rows.Row:
        by_column = {place[c["column"]]: cell_text(c) for c in item["cells"]}
        cells = tuple(by_column.get(i, "").strip() for i in range(width))
        return table_rows.Row("", "", "table", None, cells)

    return table_rows.damage(as_row(row), [as_row(other) for other in table["rows"] if other is not row])


class PageText:
    """`_PdfText` of one original, asked in the document sandbox: PDFium is never loaded into this process."""

    def __init__(self, data: bytes):
        self._data = data
        self._known: dict[tuple, object] = {}

    def _ask(self, method: str, *args):
        key = (method, repr(args))
        if key not in self._known:
            self._known[key] = sandbox.call(_ask_page, Path("original.pdf"), method, list(args), data=self._data)
        return self._known[key]

    def close(self) -> None:
        self._known.clear()

    def size(self, page_number: int) -> tuple[float, float]:
        return self._ask("size", page_number)

    @property
    def page_count(self) -> int:
        return self._ask("count")

    def within(self, page_number: int, box: dict) -> str:
        return self._ask("within", page_number, box)

    def centred(self, page_number: int) -> list[tuple[str, float, float]]:
        return self._ask("centred", page_number)


def _ask_page(path: Path, method: str, args: list):
    """Runs inside the sandbox."""
    pages = _PdfText(path.read_bytes())
    try:
        if method == "count":
            return pages.page_count
        if method == "centred":
            return _centred(pages, *args)
        return getattr(pages, method)(*args)
    finally:
        pages.close()


class _PdfText:
    """The text layer of a PDF, read by region."""

    def __init__(self, data: bytes):
        import pypdfium2 as pdfium

        self._pdf = pdfium.PdfDocument(data)
        self._pages: dict[int, tuple] = {}

    def close(self) -> None:
        for text_page, _height, page in self._pages.values():
            text_page.close()
            page.close()
        self._pages.clear()
        self._pdf.close()

    def size(self, page_number: int) -> tuple[float, float]:
        """``(width, height)`` of a page, in points."""
        page = self._pdf[page_number - 1]
        try:
            return page.get_width(), page.get_height()
        finally:
            page.close()

    @property
    def page_count(self) -> int:
        return len(self._pdf)

    def within(self, page_number: int, box: dict) -> str:
        if page_number not in self._pages:
            page = self._pdf[page_number - 1]
            self._pages[page_number] = (page.get_textpage(), page.get_height(), page)
        text_page, height, _page = self._pages[page_number]
        if box.get("origin") == "TOPLEFT":
            bottom, top = height - box["b"], height - box["t"]
        else:
            bottom, top = box["b"], box["t"]
        return text_page.get_text_bounded(
            left=box["l"] - _BOX_PADDING, bottom=bottom - _BOX_PADDING,
            right=box["r"] + _BOX_PADDING, top=top + _BOX_PADDING,
        )


def _centred(self, page_number: int) -> list[tuple[str, float, float]]:
    """``(character, centre x, centre y)`` of every character of a page, in the page's own (bottom-left) coordinates; cached."""
    cache = self.__dict__.setdefault("_centres", {})
    if page_number not in cache:
        if page_number not in self._pages:
            page = self._pdf[page_number - 1]
            self._pages[page_number] = (page.get_textpage(), page.get_height(), page)
        text_page = self._pages[page_number][0]
        count = text_page.count_chars()
        whole = text_page.get_text_range(0, count) if count else ""
        chars = list(whole) if len(whole) == count else [text_page.get_text_range(i, 1) for i in range(count)]
        out = []
        for index, char in enumerate(chars):
            if not char.strip():
                continue
            left, bottom, right, top = text_page.get_charbox(index)
            out.append((char, (left + right) / 2, (bottom + top) / 2))
        cache[page_number] = out
    return cache[page_number]


def _text_centred_in(self, page_number: int, box: dict) -> str:
    """The text of the characters whose CENTRE lies in ``box`` (padded), in reading order. A character that merely touches the
    box (the descender of a letter in the line above, a header's "y" over a tightly packed first row) is not part of the cell
    it overlaps; reading by intersection made such a row disagree with its own page."""
    height = self.size(page_number)[1]
    if box.get("origin") == "TOPLEFT":
        bottom, top = height - box["b"], height - box["t"]
    else:
        bottom, top = box["b"], box["t"]
    left, right = box["l"] - _BOX_PADDING, box["r"] + _BOX_PADDING
    low, high = bottom - _BOX_PADDING, top + _BOX_PADDING
    return "".join(ch for ch, cx, cy in self.centred(page_number) if left <= cx <= right and low <= cy <= high)


PageText.text_centred_in = _text_centred_in  # type: ignore[attr-defined]


_DASH_MAP = str.maketrans({"\u2014": "-", "\u2013": "-", "\u2212": "-", "\u2012": "-", "\u2010": "-", "\u2011": "-"})
_STRAY_EDGE = ",.;:'\"`|"
_CLIP_WIDEN = 4.0  # points: how far a clipped cell box may be read past its right/left edge to finish a word the box cut in two


def _squeezed(text: str) -> str:
    """The text without spacing or soft hyphens, every dash character read as one hyphen: the page prints an en dash where the
    stored cell has " - ", and the extraction may drop or add the spaces around it."""
    return "".join(text.replace("­", "").replace("￾", "").translate(_DASH_MAP).split())


def _agrees(seen: str, value: str) -> bool:
    return _squeezed(seen) == _squeezed(value)


def _cell_agrees(pages: "PageText", page: int, bbox: dict, value: str) -> bool:
    """Whether the page shows ``value`` in the cell's box. Three honest reasons for a first disagreement are reconciled, and nothing
    else is: (1) a punctuation mark of the neighbouring cell at the box edge (",5,403" for "5,403"); (2) a parser box that stops a
    character or two short of its own text ("Safeguardin" for "Safeguarding"): the box is read again a few points wider and must
    then show EXACTLY the stored text; (3) dash spelling. A cell whose text really differs from the page (a changed digit, a
    different word) still disagrees under all three."""
    seen = pages.text_centred_in(page, bbox)
    if _agrees(seen, value):
        return True
    squeezed = _squeezed(seen)
    stripped = squeezed.strip(_STRAY_EDGE)
    target = _squeezed(value)
    if stripped and stripped != squeezed and stripped == target and target == target.strip(_STRAY_EDGE):
        return True  # stray edge punctuation only, and the stored value itself carries none
    if squeezed and (target.startswith(squeezed) or target.endswith(squeezed)) and len(target) - len(squeezed) <= 12:
        reach = min(_CLIP_WIDEN + 3.0 * (len(target) - len(squeezed)), 6 * _CLIP_WIDEN)  # about one character width per missing character
        wide = dict(bbox)
        wide["l"], wide["r"] = bbox["l"] - reach, bbox["r"] + reach
        if _agrees(pages.text_centred_in(page, wide), value):
            return True
    return False


def page_disagrees(pages: PageText, row: dict) -> str | None:
    """The first cell of ``row`` whose text is not what the page shows in its
    box; ``None`` when every filled cell agrees."""
    for cell in row["cells"]:
        pieces = [(cell.get("value"), cell.get("locator", {})),
                  *((c["value"], c["locator"]) for c in cell.get("continuation", []))]
        for value, where in pieces:
            if not str(value or "").strip():
                continue
            if not where.get("bbox") or not where.get("page"):
                return f"a value has no position on the page ({value!r})"
            if not _cell_agrees(pages, where["page"], where["bbox"], str(value)):
                return f"the page does not show {value!r} where the table has it"
    return None


def _union(box: dict, others: list[dict]) -> dict:
    """``box`` stretched to cover ``others``, in ``box``'s coordinate origin
    (boxes of the other origin cannot be combined without the page and are
    left out)."""
    same = [o for o in others if o.get("origin") == box.get("origin")]
    topleft = box.get("origin") == "TOPLEFT"
    return {
        "origin": box.get("origin"),
        "l": min([box["l"], *(o["l"] for o in same)]), "r": max([box["r"], *(o["r"] for o in same)]),
        "t": (min if topleft else max)([box["t"], *(o["t"] for o in same)]),
        "b": (max if topleft else min)([box["b"], *(o["b"] for o in same)]),
    }


def _boxes(row: dict, place: dict[int, int] | None = None) -> list[tuple[int, int, float, float, float, float]]:
    """``(column, columns spanned, left, right, low, high)`` per printed cell of
    one row, with heights measured upwards whatever the box's origin. ``place`` maps a column added for a
    changed heading block to the printed column it repeats."""
    out = []
    for cell in row["cells"]:
        box = cell.get("locator", {}).get("bbox")
        if not box or not str(cell.get("value") or "").strip() or "merged_from_row" in cell:
            continue
        upwards = box.get("origin") != "TOPLEFT"
        low, high = sorted((box["b"], box["t"]) if upwards else (-box["b"], -box["t"]))
        out.append(((place or {}).get(cell["column"], cell["column"]), cell.get("column_span", 1), box["l"], box["r"], low, high))
    return out


def misplaced(table: dict, row: dict, tolerance: float = 0.0) -> str | None:
    """Whether a value of ``row`` is printed somewhere other than under its own
    column and on its own line: the sign of cells filed wrongly even though each
    one matches the page. ``tolerance`` (default 0, the original behaviour) is the share of a value's own printed
    width that may overlap another column's usual extent before it counts as reaching into it: neighbouring
    right-aligned columns can touch by a fraction of a point without any value being misfiled."""
    place = {i: c.get("block_origin", i) for i, c in enumerate(table["columns"])}
    mine = _boxes(row, place)
    if not mine:
        return None
    part = row["locator"].get("part", 0)
    extents: dict[int, tuple[float, float]] = {}
    for column in sorted(set(place.values())):
        spans = [(b[2], b[3]) for other in table["rows"] for b in _boxes(other, place) if b[0] == column and b[1] == 1]
        if spans:
            extents[column] = (median(s[0] for s in spans), median(s[1] for s in spans))
    for column, span, left, right, _low, _high in mine:
        own = range(column, column + span)
        if column in extents and not any(
            left < extents[c][1] and right > extents[c][0] for c in own if c in extents
        ):
            return "a value is not printed under its column"
        if any(min(right, r) - max(left, lft) > tolerance * (right - left) and left < r and right > lft
               for c, (lft, r) in extents.items() if c not in own):
            return "a value reaches into another column"
    for other in table["rows"]:
        if other is row or other["locator"].get("part", 0) != part:
            continue
        theirs = _boxes(other, place)
        if not theirs:
            continue
        line = median((b[4] + b[5]) / 2 for b in theirs)
        if any(low < line < high for *_, low, high in mine):
            return "a value covers more than one line of the table"
    return None


_DASHES = str.maketrans({"\u2014": "-", "\u2013": "-", "\u2212": "-", "\u2012": "-", "\u2010": "-", "\u2011": "-"})


def _tokens(text: str) -> list[str]:
    """Whitespace tokens with the dash characters read as one: the page prints an em dash where the cell stores a hyphen."""
    return str(text).translate(_DASHES).split()


def region_leftover(pages: PageText, table: dict) -> str | None:
    """Words printed inside the table's area that no cell or heading holds: a
    sign that a row or value was not read."""
    for number, part in enumerate(table.get("parts", [])):
        printed: Counter = Counter()
        for where in part["locators"]:
            if where.get("bbox"):
                # The table's box can be tighter than the text in it, which would
                # cut words in half: widen it to the cells on that page.
                cells = [
                    c["locator"]["bbox"] for r in table["rows"] if r["locator"].get("part", 0) == number
                    for c in r["cells"] if c["locator"].get("bbox") and c["locator"].get("page") == where["page"]
                ]
                printed.update(_tokens(pages.within(where["page"], _union(where["bbox"], cells))))
        if not printed:
            return "part of the table has no readable text on its page"
        held: Counter = Counter()
        for row in table["rows"]:
            for cell in row["cells"]:
                if row["locator"].get("part") == number:
                    held.update(_tokens(cell.get("value") or ""))
                if cell.get("continuation"):
                    for piece in cell["continuation"]:
                        if piece["locator"].get("page") == part["locators"][0]["page"]:
                            held.update(_tokens(piece["value"]))
        if part.get("header") == "printed":
            for column in table["columns"]:
                for name in column["header_path"]:
                    held.update(_tokens(name))
        extra = printed - held
        if extra:
            # The text layer sometimes fuses the narrow cells of one row into a single token ("B2", "5", "6" -> "B256"). That is
            # no unread text when every character printed there is a character some cell holds.
            chars_printed = Counter(ch for token in printed.elements() for ch in token)
            chars_held = Counter(ch for token in held.elements() for ch in token)
            if not (chars_printed - chars_held):
                continue
            sample = " ".join(list(extra)[:4])
            return f"page {part['locators'][0]['page']} shows text in the table that was not read ({sample!r})"
    return None


def _placed(pages: PageText, part: dict) -> dict | None:
    """Where a table part sits: its page, its sides, and how far it is from the
    head and foot of the page, as shares of the page."""
    where = part["locators"][0] if part.get("locators") else {}
    box = where.get("bbox")
    if not box:
        return None
    width, height = pages.size(where["page"])
    if box.get("origin") == "TOPLEFT":
        head, foot = box["t"], height - box["b"]
    else:
        head, foot = height - box["t"], box["b"]
    return {
        "page": where["page"], "left": box["l"] / width, "right": box["r"] / width,
        "head": head / height, "foot": foot / height,
    }


def continuation_risk(pages: PageText, record: dict, table: dict) -> str | None:
    """Whether the table may carry on beyond what was read as this table. The
    parser can return one printed table as several, with other headings or
    another number of columns, or read its remainder as ordinary text; either
    way a total over this part would look complete and be wrong."""
    own = [_placed(pages, part) for part in table.get("parts", [])]
    if not own or None in own:
        return "the table has no position on its page"
    first, last = own[0], own[-1]

    def same_sides(a: dict, b: dict) -> bool:
        return abs(a["left"] - b["left"]) < _SIDE_SLACK and abs(a["right"] - b["right"]) < _SIDE_SLACK

    for other in record["tables"]:
        if other["id"] == table["id"]:
            continue
        for part in other.get("parts", []):
            near = _placed(pages, part)
            if near is None:
                continue
            after = near["page"] == last["page"] + 1 and last["foot"] < _PAGE_EDGE and near["head"] < _PAGE_EDGE
            before = near["page"] == first["page"] - 1 and first["head"] < _PAGE_EDGE and near["foot"] < _PAGE_EDGE
            if (after and same_sides(last, near)) or (before and same_sides(first, near)):
                if _separately_titled(record, table, other):
                    continue  # its own title and closing line sit between the two: another statement
                return f"a table on page {near['page']} may be the rest of it"
    if last["foot"] < _PAGE_EDGE and last["page"] < pages.page_count:
        following = next((
            b for b in record["blocks"]
            if b["kind"] != "furniture" and b["locators"] and b["locators"][0]["page"] == last["page"] + 1
        ), None)
        if following is not None and following["kind"] not in ("heading", "table"):
            return f"it reaches the foot of page {last['page']} and the next page starts with unread-as-table text"
    return None


_BODY_KINDS = frozenset({"heading", "paragraph", "list_item", "caption", "text"})


def _block_index(record: dict, table: dict) -> tuple[int, int] | None:
    refs = {p.get("source_ref") for p in table.get("parts", []) if p.get("source_ref")}
    at = [i for i, b in enumerate(record.get("blocks", [])) if b.get("source_ref") in refs]
    return (min(at), max(at)) if at else None


def _separately_titled(record: dict, table: dict, other: dict) -> bool:
    """Two similar tables are not one table split by a page break when, between them, the document prints text of its own: a
    closing line after the first ("See accompanying notes ...") or a title before the second ("Consolidated Statements of Cash
    Flows"). Page furniture, and lines repeated at the head of three or more pages (a running organisation name), do not count,
    and a "(continued)" line says the opposite. A continuation has only furniture and a repeated header between its parts."""
    a, b = _block_index(record, table), _block_index(record, other)
    if a is None or b is None:
        return False
    first, second = (a, b) if a[0] < b[0] else (b, a)
    blocks = record.get("blocks", [])
    pages_of: dict[str, set[int]] = {}
    for blk in blocks:
        text = " ".join(str(blk.get("text") or "").split()).casefold()
        if text and blk.get("locators"):
            pages_of.setdefault(text, set()).add(blk["locators"][0].get("page"))
    between = [blk for blk in blocks[first[1] + 1: second[0]] if blk.get("kind") in _BODY_KINDS]
    texts = [" ".join(str(blk.get("text") or "").split()).casefold() for blk in between]
    if any("continued" in t for t in texts):
        return False
    return any(t and len(pages_of.get(t, ())) < 3 for t in texts)


def _may_continue(record: dict, table: dict) -> str | None:
    pages = [p["locators"][0]["page"] for p in table.get("parts", []) if p["locators"]]
    if not pages:
        return "the table has no page position"
    names = [fold(c["name"]) for c in table["columns"]]
    for other in record["tables"]:
        if other["id"] == table["id"] or len(other["columns"]) != len(table["columns"]):
            continue
        near = [p["locators"][0]["page"] for p in other.get("parts", []) if p["locators"]]
        alike = other["header_basis"] == "none" or [fold(c["name"]) for c in other["columns"]] == names
        if alike and near and min(near) <= max(pages) + 1 and max(near) >= min(pages) - 1:
            if _separately_titled(record, table, other):
                continue  # it has its own title and closing line: another statement, not the rest of this table
            return f"a similar table on page {min(near)} may belong to it"
    return None


def structure_problem(record: dict, table: dict) -> str | None:
    """Why the table cannot be taken to be complete and correctly labelled, from
    the record alone."""
    kind = record["kind"]
    if table["header_basis"] == "none":
        return "its column headings are not known"
    columns, rows = table["columns"], table["rows"]
    if sum(not c["header_path"] for c in columns) * 2 > len(columns):
        return "most columns have no heading, so the headings may not be where they were read"
    if kind == "workbook":
        if table.get("filtered"):
            return "the sheet has an active filter, so which rows count is not clear"
        numbers = [r["locator"]["row"] for r in rows]
        if numbers and numbers != list(range(numbers[0], numbers[0] + len(numbers))):
            return "the sheet has blank rows inside the data and may hold more than one table"
    elif kind == "csv":
        if "fallback" in str(table.get("encoding", "")):
            return "the file's text encoding could not be established"
        numbers = [r["locator"]["record"] for r in rows]
        first_data = int(table.get("header_record") or 1) + 1
        if numbers and numbers != list(range(first_data, first_data + len(numbers))):
            return "the file has blank records inside the data and may hold more than one table"
        if any(len(r["cells"]) != len(columns) for r in rows):
            return "some records have a different number of fields from the headings"
    elif str(record.get("identity", {}).get("file_name", "")).lower().endswith(".docx"):
        # A DOCX table is one element of the file, with no page layout to continue across. Two tables with the same headings in
        # one document may still be one table split by the author, so the table is not taken to be whole then.
        names = tuple(" ".join(c["header_path"]).casefold() for c in columns)
        if any(other["id"] != table["id"] and tuple(" ".join(c["header_path"]).casefold() for c in other["columns"]) == names
               for other in record["tables"]):
            return "another table in the document has the same headings and may be its continuation"
        if any(not r["cells"] for r in rows):
            return "a row has no cells"
    else:
        return _may_continue(record, table)
    return None


def summary_reason(row: dict, columns: list[dict]) -> str | None:
    """Whether ``row`` looks like a total or subtotal line."""
    wanted = {c["id"] for c in columns}
    for cell in row["cells"]:
        if cell.get("value_type") == "text" and not is_missing(cell) and _SUMMARY_RE.search(cell_text(cell)):
            return f"it contains {cell_text(cell)!r}"
        if cell["column_id"] in wanted and _SUMMARY_FORMULA_RE.match(str(cell.get("formula") or "")):
            return f"it is the formula {cell['formula']}"
    return None
