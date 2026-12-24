"""A damaged PDF table is read again from the page's text; anything doubtful stays as parsed."""

from __future__ import annotations

import shutil
from types import SimpleNamespace

import pytest

from docket.documents.parsing import table_text_recovery as T

pytestmark = pytest.mark.skipif(shutil.which("pdftotext") is None, reason="pdftotext is not installed")

HEAD = [(50, 700, "Line"), (230, 700, "2023"), (330, 700, "2024"), (400, 700, "Line"),
        (210, 685, "Nov."), (260, 685, "Dec."), (310, 685, "Jan."), (360, 685, "Feb.")]
ROWS = [
    ("1", "Personal income", ["10.5", "11.5", "12.5", "13.5"]),
    ("2", "Wages", ["1.5", "2.5", "-3.5", "4.5"]),
    ("3", "Goods", ["5.1", "6.1", "7.1", "8.1"]),
    ("4", "Services", ["9.1", "9.2", "9.3", "9.4"]),
    ("5", "Saving", ["0.1", "0.2", "0.3", "0.4"]),
]


def _pdf(items) -> bytes:
    """One page, Helvetica 9 pt; ``items`` are (x, y, text), y up from the foot."""
    stream = "BT /F1 9 Tf\n" + "".join(f"1 0 0 1 {x} {y} Tm ({t}) Tj\n" for x, y, t in items) + "ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = "%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n"
    start = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n"
    out += "".join(f"{o:010d} 00000 n \n" for o in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n"
    return out.encode()


def _items(rows=ROWS):
    items = list(HEAD)
    y = 670
    for ident, label, values in rows:
        items.append((50, y, ident))
        items.append((70, y, label))
        for x, value in zip((205, 255, 305, 355), values):
            items.append((x, y, value))
        items.append((405, y, ident))
        y -= 14
    return items


@pytest.fixture
def pdf(tmp_path):
    path = tmp_path / "t.pdf"
    path.write_bytes(_pdf(_items()))
    return path


def _document(rows_of_cells):
    from docling_core.types.doc.base import BoundingBox, CoordOrigin
    from docling_core.types.doc.document import TableCell, TableData

    cells = [
        TableCell(text=text, start_row_offset_idx=r, end_row_offset_idx=r + 1, start_col_offset_idx=c,
                  end_col_offset_idx=c + 1, row_span=1, col_span=1, column_header=r == 0,
                  bbox=BoundingBox(l=40, t=60, r=420, b=200, coord_origin=CoordOrigin.TOPLEFT))
        for r, row in enumerate(rows_of_cells) for c, text in enumerate(row)
    ]
    data = TableData(table_cells=cells, num_rows=len(rows_of_cells), num_cols=len(rows_of_cells[0]))
    prov = SimpleNamespace(page_no=1, bbox=BoundingBox(l=40, t=60, r=420, b=220,
                                                       coord_origin=CoordOrigin.TOPLEFT))
    table = SimpleNamespace(prov=[prov], data=data)
    document = SimpleNamespace(tables=[table], pages={1: SimpleNamespace(size=SimpleNamespace(height=792.0))})
    return document, table


def _damaged_rows():
    rows = [["Line", "", "Nov.", "Dec.", "Jan.", "Feb.", "Line"]]
    for ident, label, values in ROWS:
        rows.append([ident, label, *values, ident])
    rows[2][3:5] = ["2.5 -3.5", ""]  # two values in one cell
    return rows


def test_looks_damaged_on_fused_cell_and_not_on_a_clean_table():
    clean = [[i, "x", "1.5", "2.5", "3.5", "4.5", i] for i in "12345"]
    assert not T.looks_damaged(clean)
    assert T.looks_damaged(_damaged_rows())
    assert T.looks_damaged([["h", "a"], ["1", "x", "1.5 2.5"], ["2", "y", "3.5", "4.5"]])


def test_damaged_table_is_refiled_from_the_page_text(pdf):
    document, table = _document(_damaged_rows())
    assert T.recover_damaged_tables(document, pdf) == 1
    cells = table.data.table_cells
    by = {}
    for c in cells:
        by.setdefault(c.start_row_offset_idx, {})[c.start_col_offset_idx] = c
    heads = [r for r in by.values() if any(c.column_header for c in r.values())]
    assert len(heads) == 2  # the year tier and the month tier
    month = heads[-1]
    assert [month[i].text for i in range(2, 6)] == ["Nov.", "Dec.", "Jan.", "Feb."]
    years = heads[0]
    assert (years[2].text, years[2].col_span, years[4].text, years[4].col_span) == ("2023", 2, "2024", 2)
    body = {r: v for r, v in by.items() if not any(c.column_header for c in v.values())}
    assert len(body) == 5
    wages = next(v for v in body.values() if v[1].text == "Wages")
    assert [wages[i].text for i in range(2, 6)] == ["1.5", "2.5", "-3.5", "4.5"]
    assert wages[0].text == wages[6].text == "2"
    assert table.data.num_cols == 7 and table.data.num_rows == 7


def test_clean_table_is_left_alone(pdf):
    clean = [["Line", "", "Nov.", "Dec.", "Jan.", "Feb.", "Line"]]
    clean += [[i, label, *values, i] for i, label, values in ROWS]
    document, table = _document(clean)
    before = [c.text for c in table.data.table_cells]
    assert T.recover_damaged_tables(document, pdf) == 0
    assert [c.text for c in table.data.table_cells] == before


def test_a_row_with_a_missing_value_keeps_the_parse(tmp_path):
    rows = [*ROWS[:2], ("3", "Goods", ["5.1", "6.1", "7.1"]), *ROWS[3:]]
    path = tmp_path / "gap.pdf"
    path.write_bytes(_pdf(_items(rows)))
    document, table = _document(_damaged_rows())
    before = [c.text for c in table.data.table_cells]
    assert T.recover_damaged_tables(document, path) == 0
    assert [c.text for c in table.data.table_cells] == before


def test_a_value_the_parser_read_but_the_page_rows_lack_keeps_the_parse(pdf):
    damaged = _damaged_rows()
    damaged[1][2] = "99.9"
    document, table = _document(damaged)
    assert T.recover_damaged_tables(document, pdf) == 0


def test_line_numbers_that_disagree_keep_the_parse(tmp_path):
    items = _items()
    items.append((405, 656, "9"))  # the right line number of row 2 is changed below
    items = [(x, y, "9" if (x, y) == (405, 656) and t == "2" else t) for x, y, t in items]
    path = tmp_path / "ids.pdf"
    path.write_bytes(_pdf(items))
    document, _table = _document(_damaged_rows())
    assert T.recover_damaged_tables(document, path) == 0


def test_without_pdftotext_nothing_changes(pdf, monkeypatch):
    monkeypatch.setattr(T.shutil, "which", lambda name: None)
    document, table = _document(_damaged_rows())
    assert T.recover_damaged_tables(document, pdf) == 0
