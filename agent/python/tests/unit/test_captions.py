"""Caption recovery: nearest printed caption only, and never one already carried by another table of the document."""
from docket.intelligence.tables.captions import DocumentCaptions
from docket.intelligence.tables.engine import caption_lines


def test_the_caption_nearest_the_table_is_taken_even_after_a_source_prefix():
    text = "Table 3. Older caption (Months)\r\nsome rows\r\nSource: Bureau Table 4. Real spending by type (Months)\r\n2023 2024"
    assert caption_lines(text) == ("Table 4. Real spending by type (Months)",)


def test_no_caption_line_gives_nothing():
    assert caption_lines("2023  2024\nNov. Dec.") == ()


class _Engine:
    def __init__(self, stored, recovered):
        self.stored, self.recovered = stored, recovered

    def table_context(self, version_id, table, allowed):
        return self.stored.get(table["id"], ())

    def recovered_caption(self, version_id, table, allowed):
        return self.recovered.get(table["id"], ())


def _records():
    return {"v": {"tables": [{"id": "t1"}, {"id": "t2"}, {"id": "t3"}]}}


def test_a_recovered_caption_fills_an_uncaptioned_table_only():
    eng = _Engine({"t1": ("Table 1. A",), "t3": ("Table 3. C",)}, {"t2": ("Table 2. B",)})
    cap = DocumentCaptions(eng, ["v"], _records())
    assert cap("v", {"id": "t2"}) == ("Table 2. B",) and cap("v", {"id": "t1"}) == ()


def test_a_recovered_number_already_carried_by_another_table_is_rejected():
    eng = _Engine({"t1": ("Table 1. A",)}, {"t2": ("Table 1. A",)})  # the page printed the earlier table's caption
    assert DocumentCaptions(eng, ["v"], _records())("v", {"id": "t2"}) == ()


def test_an_unauthorized_version_yields_nothing():
    eng = _Engine({}, {"t2": ("Table 2. B",)})
    assert DocumentCaptions(eng, [], _records())("v", {"id": "t2"}) == ()
