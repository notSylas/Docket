"""Repairs for two defects in the tables Docling extracts from PDFs.

Both work only from geometry the parser itself recorded, and leave a table
untouched whenever that geometry does not settle the answer.

1. Column order. The table model sometimes numbers the cells of a row out of
   order (a row's first printed cell ends up in the last column) while their
   bounding boxes stay correct.
2. Continuation headings. A table that runs onto the next page is returned as
   a separate table with no column headings, or with a wrapped fragment of the
   previous page's last row marked as the heading.
"""

from __future__ import annotations

from statistics import median
from typing import Any

# A table counts as "ending at the foot" / "starting at the head" of a page when
# its edge is within this fraction of the page height from that edge.
_PAGE_EDGE_FRACTION = 0.2


def repair_tables(document: Any) -> dict[str, int]:
    """Repair ``document``'s tables in place; returns what was changed."""
    if not getattr(document, "tables", None):
        return {"rows_reordered": 0, "headings_carried": 0}
    reordered = sum(_reorder_rows(table) for table in document.tables)
    headed = _carry_headings(document)
    return {"rows_reordered": reordered, "headings_carried": headed}


def _text(cell: Any) -> str:
    return (cell.text or "").strip()


def _rows(table: Any) -> dict[int, list[Any]]:
    rows: dict[int, list[Any]] = {}
    for cell in table.data.table_cells:
        rows.setdefault(cell.start_row_offset_idx, []).append(cell)
    for cells in rows.values():
        cells.sort(key=lambda c: c.start_col_offset_idx)
    return rows


def _unmerged(cells: list[Any]) -> bool:
    """No merged cell and no column claimed twice (a blank cell may be absent)."""
    return len({c.start_col_offset_idx for c in cells}) == len(cells) and all(
        c.row_span == 1 and c.col_span == 1 for c in cells
    )


def _plain_row(cells: list[Any]) -> bool:
    """Unmerged, and every printed cell located."""
    return _unmerged(cells) and all(c.bbox is not None for c in cells if _text(c))


def _out_of_order(cells: list[Any]) -> bool:
    """True when a later column's text is printed wholly left of an earlier one."""
    boxes = [c.bbox for c in cells if _text(c) and c.bbox is not None]
    return any(later.r <= earlier.l for i, earlier in enumerate(boxes) for later in boxes[i + 1 :])


def _column_extents(rows: list[list[Any]], num_cols: int) -> list[tuple[float, float] | None]:
    extents: list[tuple[float, float] | None] = []
    for col in range(num_cols):
        boxes = [
            c.bbox for cells in rows for c in cells if c.start_col_offset_idx == col and _text(c) and c.bbox is not None
        ]
        extents.append((median(b.l for b in boxes), median(b.r for b in boxes)) if boxes else None)
    return extents


def _reorder_rows(table: Any) -> int:
    num_cols = table.data.num_cols
    plain = [cells for cells in _rows(table).values() if _plain_row(cells)]
    sound = [cells for cells in plain if not _out_of_order(cells) and sum(bool(_text(c)) for c in cells) >= 2]
    # With no correctly ordered row there is nothing to say which direction the
    # table reads (it may be right to left), so nothing is moved.
    if not sound:
        return 0
    extents = _column_extents(sound, num_cols)
    changed = 0
    for cells in plain:
        if not _out_of_order(cells):
            continue
        printed = sorted((c for c in cells if _text(c)), key=lambda c: c.bbox.l)
        if any(a.bbox.r > b.bbox.l for a, b in zip(printed, printed[1:])):
            continue  # overlapping boxes: left-to-right order is not settled
        if len(printed) == num_cols:
            targets: list[int] = list(range(num_cols))
        else:
            targets = []
            for cell in printed:
                free = [
                    col
                    for col, extent in enumerate(extents)
                    if extent is not None
                    and (not targets or col > targets[-1])
                    and cell.bbox.l < extent[1]
                    and cell.bbox.r > extent[0]
                ]
                if not free:
                    break
                targets.append(free[0])
            if len(targets) != len(printed):
                continue
        empty = [c for c in cells if not _text(c)]
        spare = [col for col in range(num_cols) if col not in targets]
        for cell, col in [*zip(printed, targets), *zip(empty, spare)]:
            cell.start_col_offset_idx, cell.end_col_offset_idx = col, col + 1
        changed += 1
    if changed:
        table.data.table_cells.sort(key=lambda c: (c.start_row_offset_idx, c.start_col_offset_idx))
    return changed


def _heading_rows(table: Any) -> list[int]:
    return sorted(i for i, cells in _rows(table).items() if any(c.column_header for c in cells))


def _is_fragment(cells: list[Any], num_cols: int) -> bool:
    """A wrapped remainder of a row: most of its columns are blank."""
    return sum(bool(_text(c)) for c in cells) * 2 < num_cols


def _continues(document: Any, previous: Any, table: Any) -> bool:
    if len(previous.prov) != 1 or len(table.prov) != 1:
        return False
    before, after = previous.prov[0], table.prov[0]
    if after.page_no != before.page_no + 1 or previous.data.num_cols != table.data.num_cols:
        return False
    pages = document.pages
    foot = before.bbox.to_top_left_origin(pages[before.page_no].size.height)
    head = after.bbox.to_top_left_origin(pages[after.page_no].size.height)
    if foot.b < pages[before.page_no].size.height * (1 - _PAGE_EDGE_FRACTION):
        return False
    if head.t > pages[after.page_no].size.height * _PAGE_EDGE_FRACTION:
        return False
    # Same columns in the same places.
    num_cols = table.data.num_cols
    first = _column_extents(list(_rows(previous).values()), num_cols)
    second = _column_extents(list(_rows(table).values()), num_cols)
    return all(
        a is not None and b is not None and a[0] < b[1] and b[0] < a[1] for a, b in zip(first, second)
    )


def _carry_headings(document: Any) -> int:
    from docling_core.types.doc import TableItem

    carried = 0
    previous = None
    for item, _level in document.iterate_items():
        if not isinstance(item, TableItem):
            previous = None  # anything in between ends the continuation
            continue
        if previous is not None and item.data.num_cols > 1 and _continues(document, previous, item):
            carried += _prepend_heading(previous, item)
        previous = item
    return carried


def _prepend_heading(previous: Any, table: Any) -> int:
    num_cols = table.data.num_cols
    source_rows = _rows(previous)
    heading = _heading_rows(previous)
    # Only a simple, single, fully labelled heading row is carried over.
    labels = source_rows.get(0, [])
    if heading != [0] or len(labels) != num_cols or not _unmerged(labels) or not all(map(_text, labels)):
        return 0
    rows = _rows(table)
    own = _heading_rows(table)
    if own and not (own == [0] and _is_fragment(rows[0], num_cols)):
        return 0  # the table has headings of its own
    for cell in table.data.table_cells:
        cell.column_header = False
        cell.start_row_offset_idx += 1
        cell.end_row_offset_idx += 1
    # No bounding box: the heading is not printed on this page.
    copies = [c.model_copy(update={"bbox": None}) for c in labels]
    table.data.table_cells[:0] = copies
    table.data.num_rows += 1
    return 1
