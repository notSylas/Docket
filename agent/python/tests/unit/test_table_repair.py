from docling_core.types.doc import (
    BoundingBox,
    DocItemLabel,
    DoclingDocument,
    ProvenanceItem,
    Size,
    TableCell,
    TableData,
)

from docket.documents.parsing.table_repair import repair_tables

LEFT = [90, 180, 300]
HEADER = ["Part", "Stock", "Bin"]


def _cell(row, col, text, x=None, header=False, width=40, **spans):
    x = LEFT[col] if x is None else x
    return TableCell(
        text=text,
        start_row_offset_idx=row,
        end_row_offset_idx=row + 1,
        start_col_offset_idx=col,
        end_col_offset_idx=col + spans.get("col_span", 1),
        col_span=spans.get("col_span", 1),
        column_header=header,
        bbox=BoundingBox(l=x, r=x + width, t=10 * row, b=10 * row + 8) if text else None,
    )


def _header(row=0):
    return [_cell(row, c, t, header=True) for c, t in enumerate(HEADER)]


def _plain(row, texts):
    return [_cell(row, c, t) for c, t in enumerate(texts)]


def _rotated(row, texts):
    """``texts`` in printed order, numbered so the first lands in the last column."""
    return [_cell(row, (i - 1) % 3, t, x=LEFT[i]) for i, t in enumerate(texts)]


def _document(*tables, between=None):
    """Each table is (page, top, bottom, rows) in bottom-left page coordinates."""
    doc = DoclingDocument(name="t")
    for page in range(1, max(t[0] for t in tables) + 1):
        doc.add_page(page_no=page, size=Size(width=612, height=792))
    for index, (page, top, bottom, rows) in enumerate(tables):
        if between and index:
            doc.add_text(label=DocItemLabel.TEXT, text=between)
        data = TableData(num_rows=len(rows), num_cols=3, table_cells=[c for row in rows for c in row])
        box = BoundingBox(l=80, r=520, t=top, b=bottom, coord_origin="BOTTOMLEFT")
        doc.add_table(data=data, prov=ProvenanceItem(page_no=page, bbox=box, charspan=(0, 0)))
    return doc


def _grid(table):
    return [[c.text for c in row] for row in table.data.grid]


def test_a_row_numbered_out_of_order_is_put_back_in_printed_order():
    doc = _document((1, 600, 400, [_header(), _plain(1, ["FV-1", "12", "B1"]), _rotated(2, ["FV-2", "19", "B2"])]))
    assert _grid(doc.tables[0])[2] == ["19", "B2", "FV-2"]

    assert repair_tables(doc)["rows_reordered"] == 1

    assert _grid(doc.tables[0]) == [HEADER, ["FV-1", "12", "B1"], ["FV-2", "19", "B2"]]
    assert "| FV-2" in doc.export_to_markdown()


def test_a_blank_cell_keeps_the_printed_values_under_their_own_columns():
    row = [_cell(1, 2, "FV-3", x=LEFT[0]), _cell(1, 0, "", x=0), _cell(1, 1, "B3", x=LEFT[2])]
    doc = _document((1, 600, 400, [_header(), sorted(row, key=lambda c: c.start_col_offset_idx)]))

    repair_tables(doc)

    assert _grid(doc.tables[0])[1] == ["FV-3", "", "B3"]


def test_a_row_with_no_cell_for_one_column_is_still_put_back():
    row = [_cell(1, 0, "B4 spare", x=LEFT[1]), _cell(1, 2, "FV-4", x=LEFT[0])]
    doc = _document((1, 600, 400, [_header(), row]))

    assert repair_tables(doc)["rows_reordered"] == 1
    assert _grid(doc.tables[0])[1] == ["FV-4", "B4 spare", ""]


def test_correct_rows_and_unsettled_rows_are_left_alone():
    overlapping = [_cell(2, 0, "a", x=300), _cell(2, 1, "b", x=90, width=230), _cell(2, 2, "c", x=400)]
    merged = [_cell(3, 0, "wide", x=300, col_span=2), _cell(3, 2, "left", x=90)]
    doc = _document((1, 600, 400, [_header(), _plain(1, ["FV-1", "12", "B1"]), overlapping, merged]))
    before = doc.export_to_markdown()

    assert repair_tables(doc) == {"rows_reordered": 0, "headings_carried": 0}
    assert doc.export_to_markdown() == before


def test_a_table_with_no_correctly_ordered_row_is_not_touched():
    """A right-to-left table has every row, headings included, "out of order"."""
    rows = [_rotated(0, HEADER), _rotated(1, ["x", "y", "z"])]
    doc = _document((1, 600, 400, rows))

    assert repair_tables(doc)["rows_reordered"] == 0


def _split(second_rows, *, third=None, **kwargs):
    first = (1, 700, 60, [_header(), _plain(1, ["FV-1", "12", "B1"])])
    tables = [first, (2, 730, 60, second_rows)]
    if third:
        tables.append((3, 730, 400, third))
    return _document(*tables, **kwargs)


def test_a_continued_table_gets_the_headings_across_several_pages():
    doc = _split([_plain(0, ["FV-2", "19", "B2"])], third=[_plain(0, ["FV-3", "26", "B3"])])

    assert repair_tables(doc)["headings_carried"] == 2

    assert _grid(doc.tables[1]) == [HEADER, ["FV-2", "19", "B2"]]
    assert _grid(doc.tables[2]) == [HEADER, ["FV-3", "26", "B3"]]
    assert doc.tables[2].data.grid[0][0].column_header


def test_a_wrapped_fragment_is_not_treated_as_the_heading():
    fragment = [_cell(0, 0, "", x=0), _cell(0, 1, "type U20", header=True), _cell(0, 2, "", x=0)]
    doc = _split([fragment, _plain(1, ["FV-2", "19", "B2"])])

    repair_tables(doc)

    assert _grid(doc.tables[1]) == [HEADER, ["", "type U20", ""], ["FV-2", "19", "B2"]]
    assert not any(c.column_header for c in doc.tables[1].data.grid[1])


def test_a_table_with_its_own_headings_keeps_them():
    own = [[_cell(0, c, t, header=True) for c, t in enumerate(["Name", "City", "Code"])], _plain(1, ["a", "b", "c"])]
    doc = _split(own)

    assert repair_tables(doc)["headings_carried"] == 0
    assert _grid(doc.tables[1])[0] == ["Name", "City", "Code"]


def test_headings_do_not_cross_unrelated_tables():
    row = [_plain(0, ["x", "y", "z"])]
    first = (1, 700, 60, [_header(), _plain(1, ["FV-1", "12", "B1"])])
    shifted = [[_cell(0, c, t, x=LEFT[c] + 150) for c, t in enumerate("xyz")]]
    for doc in (
        _split(row, between="A new section."),
        _document((1, 700, 400, first[3]), (2, 730, 60, row)),  # first ends mid-page
        _document(first, (2, 400, 60, [_plain(0, ["x", "y", "z"])])),  # second starts mid-page
        _document(first, (3, 730, 60, [_plain(0, ["x", "y", "z"])])),  # a page apart
        _document(first, (2, 730, 60, shifted)),  # columns elsewhere
    ):
        assert repair_tables(doc)["headings_carried"] == 0


def _marked_data(row, texts):
    """A data row the parser wrongly flagged as a heading."""
    return [_cell(row, c, t, header=True) for c, t in enumerate(texts)]


def test_a_data_row_marked_as_heading_is_neither_kept_as_one_nor_carried_on():
    page2 = [_marked_data(0, ["FV-2", "19", "B2"]), _plain(1, ["FV-3", "26", "B3"])]
    doc = _split(page2, third=[_plain(0, ["FV-4", "33", "B4"])])
    doc.tables[1].prov[0].bbox.b = 60

    assert repair_tables(doc)["headings_carried"] == 2

    assert _grid(doc.tables[1]) == [HEADER, ["FV-2", "19", "B2"], ["FV-3", "26", "B3"]]
    assert _grid(doc.tables[2]) == [HEADER, ["FV-4", "33", "B4"]]
    assert not any(c.column_header for c in doc.tables[1].data.grid[1])


def test_a_headingless_table_holding_other_kinds_of_value_is_not_given_headings():
    doc = _split([_plain(0, ["Aldwick", "19.50", "open"]), _plain(1, ["Corvale", "7.25", "shut"])])

    assert repair_tables(doc)["headings_carried"] == 0
    assert _grid(doc.tables[1])[0] == ["Aldwick", "19.50", "open"]


def test_a_repeated_heading_is_not_added_twice():
    doc = _split([_header(), _plain(1, ["FV-2", "19", "B2"])])

    assert repair_tables(doc)["headings_carried"] == 0
    assert _grid(doc.tables[1]) == [HEADER, ["FV-2", "19", "B2"]]


def test_a_first_row_that_reads_like_its_own_data_is_never_a_source_of_headings():
    first = (1, 700, 60, [_marked_data(0, ["FV-0", "5", "B0"]), _plain(1, ["FV-1", "12", "B1"])])
    doc = _document(first, (2, 730, 60, [_plain(0, ["FV-2", "19", "B2"])]))

    assert repair_tables(doc)["headings_carried"] == 0
