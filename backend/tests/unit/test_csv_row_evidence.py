"""CSV row evidence: representation, completeness, identity, quoting and bounds."""

from __future__ import annotations

import csv
import io
import json

import pytest

from docket.core.config import settings
from docket.infra.parsing.recipes import (
    FAMILY_CSV, FAMILY_TEXT, csv_recipe, recipe_family, text_recipe,
)
from docket.infra.parsing.text_family import TextFamilyParser, chunk_text
from docket.infra.retrieval.resolver import csv_descriptor, format_location


class _Chars:
    def count(self, text):
        return len(text)


def _chunks(tmp_path, content, cap=4000, name="t.csv"):
    path = tmp_path / name
    path.write_bytes(content.encode())
    parsed = TextFamilyParser().parse("s", path)
    units, chunks = chunk_text(parsed, counter=_Chars(), max_tokens=cap)
    return [(c.text, json.loads(u.locator_json), u.unit_kind) for u, c in zip(units, chunks)]


def _describe(locator, kind):
    return csv_descriptor(kind, json.dumps(locator))


def test_quotes_commas_empty_cells_and_multiline_fields_stay_with_their_record(tmp_path):
    content = (
        'id,region,units,note,optional\n'
        'R-B,South,455,"He said ""hello""",present\n'
        'R-C,"East, upper",0,"line one\nline two",\n'
        'R-D,West,,"",tail\n'
    )
    rows = _chunks(tmp_path, content)
    assert [loc["record"] for _, loc, _ in rows] == [2, 3, 4]
    for text, locator, kind in rows:
        header, record = text.split("\n", 1)
        assert header == "id,region,units,note,optional" and record in content
        values = next(csv.reader(io.StringIO(record, newline="")))
        assert len(values) == 5 == len(locator["column_names"])
        assert _describe(locator, kind) == {
            "representation": "row", "record": locator["record"],
            "column_names": ["id", "region", "units", "note", "optional"]}
    assert next(csv.reader(io.StringIO(rows[1][0].split("\n", 1)[1], newline=""))) == [
        "R-C", "East, upper", "0", "line one\nline two", ""]


def test_duplicate_rows_and_headers_keep_distinct_records_and_positions(tmp_path):
    rows = _chunks(tmp_path, "name,name,value\nSame,A,1200\nSame,A,1200\n")
    assert [loc["record"] for _, loc, _ in rows] == [2, 3]
    assert rows[0][1]["column_names"] == ["name", "name", "value"]
    assert rows[0][0] == rows[1][0]


@pytest.mark.parametrize("cap", [60, 200, 1000])
def test_every_part_of_a_long_row_says_it_is_partial_and_repeats_the_header(tmp_path, cap):
    long_value = " ".join(f"word{i}" for i in range(600))
    content = f'row_id,note,status\nLONG,"{long_value}",END\nSHORT,x,y\n'
    rows = _chunks(tmp_path, content, cap=cap)
    parts = [r for r in rows if r[1]["record"] == 2]
    assert len(parts) > 1
    record = content.split("\n")[1]
    rebuilt = ""
    for number, (text, locator, kind) in enumerate(parts, 1):
        assert len(text) <= cap
        assert (locator["row_complete"], locator["part"], locator["of"]) == (False, number, len(parts))
        assert text.startswith("row_id,note,status\n") and locator["header_repeated"] is True
        described = _describe(locator, kind)
        assert described["representation"] == "row_part"
        assert (described["record"], described["part"], described["parts"]) == (2, number, len(parts))
        location = format_location(file_name="t.csv", heading="Record 2", unit_kind=kind,
                                   locator_json=json.dumps(locator))
        assert location.endswith(f"Record 2, part {number} of {len(parts)} (partial row)")
        rebuilt += text[len("row_id,note,status\n"):]
    assert rebuilt == record  # nothing lost or duplicated
    (short,) = [r for r in rows if r[1]["record"] == 3]
    assert short[1]["row_complete"] is True


def test_a_header_too_large_to_repeat_still_leaves_parts_marked_partial(tmp_path):
    header = ",".join(f"column_{i}" for i in range(40))
    content = header + "\n" + ",".join(str(i) for i in range(40)) + "\n"
    rows = _chunks(tmp_path, content, cap=80)
    assert len(rows) > 1
    for text, locator, kind in rows:
        assert locator["row_complete"] is False and locator["header_repeated"] is False
        assert len(text) <= 80 and _describe(locator, kind)["representation"] == "row_part"


def test_rows_without_a_recorded_completeness_flag_are_never_called_complete():
    assert _describe({"record": 3, "column_names": ["a"]}, "csv_row")["representation"] == "row_part"


def test_legacy_cells_describe_themselves_as_cells():
    assert _describe({"record": 2, "column": 3, "column_name": "units"}, "csv_cell") == {
        "representation": "cell", "record": 2, "column": 3, "column_names": ["units"]}
    assert csv_descriptor("section", "{}") is None
    assert csv_descriptor("csv_row", "not json") is None


def test_column_names_are_bounded():
    described = _describe({"record": 1, "row_complete": True, "column_names": ["n" * 500] * 500}, "csv_row")
    assert len(described["column_names"]) == 100 and len(described["column_names"][0]) == 100


def test_only_csv_gets_the_new_recipe():
    for name in ("a.txt", "a.md", "a.html", "a.htm"):
        assert recipe_family(name) == FAMILY_TEXT
    assert recipe_family("a.csv") == recipe_family("A.CSV") == FAMILY_CSV
    text = text_recipe(settings, "offline-text", "1")
    # Unchanged from the released build, so stored text versions are not stale.
    assert text.splitter == f"text_exact_v1:max_tokens={settings.chunk_max_tokens}:decoded_v=1"
    assert csv_recipe(settings, "offline-text", "1").id != text.id
