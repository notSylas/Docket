"""When a PDF table may not be relied on: pure checks over structured records."""

from __future__ import annotations

import pytest

from docket.intelligence.tables.integrity import continuation_risk, inferred_reasons, misplaced


class Pages:
    page_count = 3

    def size(self, page_number):
        return 600.0, 800.0


def _part(page, top, bottom, left=80, right=520):
    return {"locators": [{"page": page, "bbox": {"l": left, "t": top, "r": right, "b": bottom,
                                                 "origin": "BOTTOMLEFT"}}]}


def _table(table_id, *parts):
    return {"id": table_id, "parts": list(parts)}


def _block(kind, page):
    return {"kind": kind, "locators": [{"page": page}]}


def _risk(table, others=(), blocks=()):
    return continuation_risk(Pages(), {"tables": [table, *others], "blocks": list(blocks)}, table)


def test_a_table_ending_mid_page_with_nothing_beside_it_is_whole():
    assert _risk(_table("a", _part(1, 700, 400))) is None


def test_a_piece_on_the_next_page_makes_both_pieces_doubtful():
    first = _table("a", _part(1, 700, 70))
    second = _table("b", _part(2, 740, 500))
    assert "page 2" in _risk(first, [second])
    assert "page 1" in _risk(second, [first])


def test_a_table_elsewhere_on_the_page_or_with_other_sides_is_not_its_rest():
    first = _table("a", _part(1, 700, 70))
    assert _risk(first, [_table("b", _part(2, 400, 200))]) is None
    assert _risk(first, [_table("b", _part(2, 740, 500, left=300, right=400))]) is None


@pytest.mark.parametrize(("kind", "doubtful"), [("paragraph", True), ("list_item", True), ("heading", False)])
def test_text_after_a_table_at_the_foot_of_a_page(kind, doubtful):
    table = _table("a", _part(1, 700, 70))
    found = _risk(table, blocks=[_block("furniture", 2), _block(kind, 2)])
    assert bool(found) is doubtful


def test_a_table_without_a_position_is_doubtful():
    assert _risk({"id": "a", "parts": []})


def _row(index, *cells, y=100.0):
    """Cells as (value, left, right), all on one printed line at height `y`."""
    return {
        "id": f"r{index}", "locator": {"part": 0, "parser_row": index + 1},
        "cells": [
            {"column": i, "value": v, "locator": {"bbox": {"l": a, "r": b, "b": y, "t": y + 10, "origin": "BOTTOMLEFT"}}}
            for i, (v, a, b) in enumerate(cells)
        ],
    }


def _grid():
    rows = [_row(n, ("P-1", 10, 50), ("valve", 100, 150), ("7", 200, 210), y=500 - 20 * n) for n in range(6)]
    return {"columns": [{}, {}, {}], "rows": rows}


def test_values_under_their_columns_and_on_their_lines_pass():
    table = _grid()
    assert all(misplaced(table, row) is None for row in table["rows"])


def test_a_value_filed_under_the_wrong_column_is_noticed():
    table = _grid()
    table["rows"][2]["cells"][0]["locator"]["bbox"].update(l=100, r=150)
    assert "column" in misplaced(table, table["rows"][2])


def test_a_value_covering_two_lines_is_noticed():
    table = _grid()
    table["rows"][2]["cells"][1]["locator"]["bbox"].update(t=table["rows"][1]["cells"][1]["locator"]["bbox"]["t"])
    assert "line" in misplaced(table, table["rows"][2])


def test_why_a_row_is_inferred():
    raw = [{"row": 0, "column": 0, "text": "a b"}]
    row = {"locator": {"part": 1, "parser_row": 1}, "cells": [{"column": 0, "value": "a"}]}
    table = {"parts": [{}, {"header": "carried", "layout": "repaired", "parser_cells": raw}]}
    assert inferred_reasons(table, row) == [
        "its column headings were carried over from an earlier page",
        "its cells were rearranged by a table repair",
    ]
    table["parts"][1]["parser_cells"] = [{"row": 0, "column": 0, "text": "a"}]
    assert len(inferred_reasons(table, row)) == 1
    row["continued"] = [{}]
    assert "rejoined" in inferred_reasons({}, row)[0]


def test_a_sub_point_touch_between_neighbours_is_noise_only_with_a_tolerance():
    table = _grid()
    box = table["rows"][2]["cells"][0]["locator"]["bbox"]
    box.update(l=10, r=100.4)  # 0.4 pt into the next column's usual extent (100 to 150): 0.4 / 90.4 of its width
    assert "another column" in misplaced(table, table["rows"][2])  # default: unchanged, strict
    assert misplaced(table, table["rows"][2], tolerance=0.1) is None


def test_a_real_intrusion_is_still_noticed_with_a_tolerance():
    table = _grid()
    table["rows"][2]["cells"][0]["locator"]["bbox"].update(l=60, r=130)  # 30 of its 70 points sit in the next column
    assert "column" in misplaced(table, table["rows"][2], tolerance=0.1)
