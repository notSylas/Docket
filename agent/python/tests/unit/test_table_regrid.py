"""Refiling a PDF table's rows from the printed positions (`docket.documents.parsing.table_regrid`)."""

from __future__ import annotations

import pytest
from docling_core.types.doc import BoundingBox, TableCell, TableData
from docling_core.types.doc.base import CoordOrigin

from docket.documents.parsing.table_regrid import Glyph, refile, regrid_tables

LEFT = [90.0, 230.0, 380.0]
CHAR, HIGH, PITCH, PAGE = 6.0, 11.0, 12.5, 792.0
HEADER = ["Code", "Owner", "Hours"]
ROWS = [["JB-1", "Aldwick", "11"], ["JB-2", "Corvale", "22"], ["JB-3", "Fernby", "33"],
        ["JB-4", "Gorsey", "44"], ["JB-5", "Halmere", "55"], ["JB-6", "Jarnby", "66"]]


def _printed(lines, tops=None):
    """Characters as the page prints them: ``lines`` of three column texts."""
    tops = tops or [100 + PITCH * i for i in range(len(lines))]
    out = []
    for line, top in zip(lines, tops):
        for col, text in enumerate(line):
            x = LEFT[col]
            for char in text:
                if char != " ":
                    out.append(Glyph(char, x, top, x + CHAR, top + HIGH))
                x += CHAR
    return out


def _table(rows, header=True):
    cells = []
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            width = CHAR * max((len(part) for part in text.split(" / ")), default=0)
            box = BoundingBox(l=LEFT[c], r=LEFT[c] + width, t=100 + PITCH * r, b=100 + PITCH * r + HIGH,
                              coord_origin=CoordOrigin.TOPLEFT) if text else None
            cells.append(TableCell(
                text=text.replace(" / ", " "), bbox=box, column_header=header and r == 0,
                start_row_offset_idx=r, end_row_offset_idx=r + 1, start_col_offset_idx=c, end_col_offset_idx=c + 1,
            ))

    class Table:
        data = TableData(num_rows=len(rows), num_cols=3, table_cells=cells)

    return Table()


def _grid(table):
    return [[cell.text for cell in row] for row in table.data.grid]


def test_two_rows_merged_by_the_parser_are_filed_separately():
    parsed = [HEADER, ROWS[0], ["JB-2 / JB-3", "Corvale / Fernby", "22"], ["", "", "33"], *ROWS[3:]]
    parsed[3] = ["", "", "33"]
    table = _table(parsed)
    assert refile(table, _printed([HEADER, *ROWS]), PAGE) == 1
    assert _grid(table) == [HEADER, *ROWS]
    assert [c.column_header for c in table.data.grid[0]] == [True] * 3
    assert not any(c.column_header for row in table.data.grid[1:] for c in row)


def test_a_value_slid_into_the_neighbouring_row_goes_back():
    parsed = [HEADER, ["JB-1", "Aldwick", "22"], ["JB-2", "Corvale", "11"], *ROWS[2:]]
    table = _table(parsed)
    assert refile(table, _printed([HEADER, *ROWS]), PAGE) == 1
    assert _grid(table) == [HEADER, *ROWS]


def test_a_table_filed_as_printed_is_not_touched():
    table = _table([HEADER, *ROWS])
    before = table.data.table_cells
    assert refile(table, _printed([HEADER, *ROWS]), PAGE) == 0
    assert table.data.table_cells is before


@pytest.mark.parametrize("change", ["missing", "extra", "different"])
def test_nothing_changes_unless_the_page_holds_exactly_the_parsed_characters(change):
    rows = [list(r) for r in ROWS]
    if change == "missing":
        rows[2][2] = "3"
    elif change == "extra":
        rows[2][2] = "333"
    else:
        rows[2][2] = "39"
    table = _table([HEADER, ["JB-1", "Aldwick", "22"], ["JB-2", "Corvale", "11"], *ROWS[2:]])
    assert refile(table, _printed([HEADER, *rows]), PAGE) == 0


def _wrapped(gap):
    """JB-3's owner wraps; ``gap`` is the spacing between its two printed lines."""
    lines = [HEADER, *ROWS[:2], ["JB-3", "Fernby", "33"], ["", "Lane", ""], *ROWS[3:]]
    tops, top = [], 100.0
    for index, line in enumerate(lines):
        if index:
            top += gap if not line[0] else PITCH
        tops.append(top)
    joined = [HEADER, *ROWS[:2], ["JB-3", "Fernby Lane", "33"], *ROWS[3:]]
    broken = [list(r) for r in joined]
    broken[1][2], broken[2][2] = broken[2][2], broken[1][2]
    return _printed(lines, tops), joined, broken


def test_a_wrapped_cell_stays_with_its_row_when_spacing_shows_it():
    glyphs, joined, broken = _wrapped(gap=11.6)
    table = _table(broken)
    assert refile(table, glyphs, PAGE) == 1
    assert _grid(table) == joined


def test_equal_spacing_leaves_a_wrapped_table_alone():
    glyphs, _, broken = _wrapped(gap=PITCH)
    assert refile(_table(broken), glyphs, PAGE) == 0


def test_a_wrapped_line_may_not_fill_a_cell_its_row_leaves_blank():
    lines = [HEADER, ROWS[0], ["JB-2", "", "22"], ["", "Corvale", ""], *ROWS[2:]]
    tops = [100, 112.5, 125, 136.6, 149.1, 161.6, 174.1, 186.6]
    broken = [HEADER, ["JB-1", "Aldwick", "22"], ["JB-2", "Corvale", "11"], *ROWS[2:]]
    assert refile(_table(broken), _printed(lines, tops), PAGE) == 0


def test_a_wrapped_heading_is_read_as_one_heading():
    header = ["Code", "Owner name", "Hours"]
    lines = [["Code", "Owner", "Hours"], ["", "name", ""], *ROWS]
    tops = [100, 111.6, *[124.1 + PITCH * i for i in range(len(ROWS))]]
    broken = [header, ["JB-1", "Aldwick", "22"], ["JB-2", "Corvale", "11"], *ROWS[2:]]
    table = _table(broken)
    assert refile(table, _printed(lines, tops), PAGE) == 1
    assert _grid(table) == [header, *ROWS]


def test_a_word_across_two_columns_keeps_the_table():
    rows = [list(r) for r in ROWS]
    broken = [HEADER, ["JB-1", "Aldwick", "22"], ["JB-2", "Corvale", "11"], *ROWS[2:]]
    glyphs = _printed([HEADER, *rows])
    wide = [Glyph(g.text, g.left, g.top, g.left + 200, g.bottom) if g.text == "G" else g for g in glyphs]
    assert refile(_table(broken), wide, PAGE) == 0


def test_text_wrapping_in_the_first_column_is_never_split_into_rows():
    """Evenly spaced lines of a wrapped label look exactly like rows."""
    labels = [["Item", "Value", ""], ["Quantity", "2", ""], ["Tunnels to be set up at", "1", ""],
              ["the data centre", "", ""], ["Failover", "Yes", ""], ["Memory", "8 GB", ""], ["Disk", "73 GB", ""]]
    parsed = [*labels[:2], ["Tunnels to be set up at the data centre", "1", ""], *labels[4:]]
    assert refile(_table(parsed), _printed(labels), PAGE) == 0


@pytest.mark.parametrize("keys", [
    ["Aldwick", "Corvale", "Fernby", "Gorsey", "Halmere", "Jarnby"],      # words: could be wrapped text
    ["JB-1", "JB-2", "revision two", "JB-4", "JB-5", "JB-6"],             # one line is not a key
    ["JB-1", "JB-2", "2027-01-01", "JB-4", "JB-5", "JB-6"],               # mixed shapes
])
def test_without_identifiers_of_one_shape_the_table_is_left_alone(keys):
    rows = [[key, *row[1:]] for key, row in zip(keys, ROWS)]
    broken = [rows[0][:2] + [rows[1][2]], rows[1][:2] + [rows[0][2]], *rows[2:]]
    assert refile(_table([HEADER, *broken]), _printed([HEADER, *rows]), PAGE) == 0


def _narrow_spaced(spaced):
    """"Aldwick Lane" printed with a space too narrow to show as a gap."""
    rows = [["JB-1", "Aldwick Lane", "11"], *ROWS[1:]]
    glyphs = _printed([HEADER, *rows])
    top = 100 + PITCH
    second = [g for g in glyphs if g.top == top and LEFT[1] + 8 * CHAR <= g.left < LEFT[2]]
    for index, g in enumerate(glyphs):
        if g in second:
            glyphs[index] = Glyph(g.text, g.left - 5, g.top, g.right - 5, g.bottom, spaced and g == second[0])
    broken = [["JB-1", "Aldwick Lane", "22"], ["JB-2", "Corvale", "11"], *ROWS[2:]]
    return glyphs, rows, _table([HEADER, *broken])


def test_a_narrow_space_in_the_text_layer_still_separates_words():
    glyphs, rows, table = _narrow_spaced(spaced=True)
    assert refile(table, glyphs, PAGE) == 1
    assert _grid(table) == [HEADER, *rows]


def test_a_table_is_kept_rather_than_rebuilt_with_words_run_together():
    glyphs, _, table = _narrow_spaced(spaced=False)
    before = table.data.table_cells
    assert refile(table, glyphs, PAGE) == 0
    assert table.data.table_cells is before


def test_merged_cells_keep_the_table():
    table = _table([HEADER, ["JB-1", "Aldwick", "22"], ["JB-2", "Corvale", "11"], *ROWS[2:]])
    table.data.table_cells[4].col_span = 2
    assert refile(table, _printed([HEADER, *ROWS]), PAGE) == 0


def test_a_scanned_page_has_no_characters_and_is_left_alone():
    assert refile(_table([HEADER, *ROWS]), [], PAGE) == 0


def test_an_unreadable_file_changes_nothing(tmp_path):
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"not a pdf")

    class Document:
        tables = [_table([HEADER, *ROWS])]

    assert regrid_tables(Document(), broken) == 0
