"""A figure keeps what it measures (dimension, unit, scale, multiplier, provenance) from the source representation to the
rendered answer, including count nouns ("thousand passengers") and qualified measures ("operating hours"). Invented data."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import docx
import pytest

from docket.documents.parsing.table_context import attach_context, is_declaration, measure_phrase, scaled_noun
from docket.intelligence.outcome import AnswerOutcome, classify
from docket.intelligence.query import verification
from docket.intelligence.tables.answer import render
from docket.intelligence.tables.units import declaration_statements, display_unit, quantity
from tests.unit.ingestion.test_int02_engine import _csv, _run, f, lib  # noqa: F401 -- `lib` is a fixture

FERRY = [["Month", "North Pier", "South Pier"], ["January", "210.0", "90.5"], ["February", "230.0", "70.5"]]


def _docx(lib, name, rows, above):
    document = docx.Document()
    document.add_paragraph(above)
    table = document.add_table(rows=len(rows), cols=len(rows[0]))
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            table.cell(r, c).text = value
    document.save(str(lib.folder / name))


@pytest.mark.parametrize(("text", "noun"), [
    ("thousand passengers", "passengers"), ("millions of passenger journeys", "passenger journeys"), ("'000 visitors", "visitors"),
    ("in thousands of persons", "persons"),
])
def test_a_scaled_count_noun_is_a_unit(text, noun):
    assert scaled_noun(text) == noun
    assert is_declaration(f"Table 4: Traffic by terminal ({text})")
    [found] = declaration_statements(f"Table 4: Traffic by terminal ({text})", "caption")
    assert found["scale"] and found["measure"] == [noun]


@pytest.mark.parametrize("text", [
    "thousands of dollars", "GBP thousands", "thousand or more", "over 2 thousand passengers", "thousand tonnes", "restated",
    "millions, except per share data", "thousand basis", "thousand in total",
])
def test_other_parentheticals_are_not_read_as_count_nouns(text):
    assert scaled_noun(text) is None


def test_a_qualified_measure_is_a_unit_and_a_bare_phrase_is_not():
    assert measure_phrase("operating hours between tasks") == "operating hours"
    assert measure_phrase("calendar days") == "calendar days"
    assert measure_phrase("hours") is None and measure_phrase("12 operating hours") is None
    [found] = declaration_statements("Table 2: Intervals (operating hours between tasks)", "caption")
    assert found["measure"] == ["operating hours"]


@pytest.mark.parametrize("representation", ["docx_caption", "csv_parenthesis", "csv_heading"])
def test_the_unit_reaches_the_answer(lib, representation):  # noqa: F811
    if representation == "docx_caption":
        _docx(lib, "ferry.docx", FERRY, "Table 1: Passengers by pier and month (thousand passengers)")
        name, column = "ferry.docx", "North Pier"
    else:
        column = "North Pier (thousand passengers)" if representation == "csv_parenthesis" else "Thousand passengers"
        _csv(lib, "ferry.csv", [["Month", column], ["January", "210.0"], ["February", "230.0"]])
        name = "ferry.csv"
    versions = lib.ingest()
    result = _run(lib, versions, name, operation="average", column=column)
    assert Decimal(result.value) == 220 and result.unit == "thousands passengers" and result.answer_status == "complete"
    assert "220.0 thousand passengers" in render(result)
    record = result.to_record()["quantity"]
    assert record["scale"] == "thousands" and record["multiplier"] == 1000 and record["measure"] == "passengers"
    assert Decimal(record["displayed_value"]) == 220 and Decimal(record["normalized_value"]) == 220_000  # applied once
    assert record["provenance"]


def test_a_quoted_cell_carries_the_unit_of_its_caption(lib):  # noqa: F811
    _docx(lib, "pump.docx", [["Task", "Interval", "Labour hours"], ["Seal check", "4,000", "3"], ["Oil change", "2,000", "1"]],
          "Table 2: Routine intervals (operating hours between tasks)")
    versions = lib.ingest()
    answer = render(_run(lib, versions, "pump.docx", operation="lookup", columns=["Interval"], filters=[f("Task", "Seal check")]))
    assert "4,000 operating hours" in answer
    other = render(_run(lib, versions, "pump.docx", operation="lookup", columns=["Labour hours"], filters=[f("Task", "Seal check")]))
    assert "operating" not in other.split("Note:")[0]  # the column's own unit is not replaced


def test_an_unapplicable_declared_unit_is_never_complete(lib):  # noqa: F811
    _docx(lib, "two.docx", FERRY, "Amounts are in thousands of pounds. Amounts are in millions of pounds.")
    versions = lib.ingest()
    result = _run(lib, versions, "two.docx", operation="lookup", columns=["North Pier"], filters=[f("Month", "January")])
    assert result.unit is None and result.answer_status == "partial"


class _Block(dict):
    pass


def test_a_caption_block_of_a_parsed_document_is_attached_to_its_table():
    blocks = [
        {"kind": "heading", "text": "Passenger traffic", "source_ref": "#/texts/0", "locators": [{"page": 1}]},
        {"kind": "paragraph", "text": "Table 1: Passengers by terminal and month, 2024 (thousand passengers)",
         "source_ref": "#/texts/1", "locators": [{"page": 1}], "parser_label": "caption"},
        {"kind": "table", "table": 0, "locators": [{"page": 1}]},
    ]
    tables = [{"columns": [], "rows": []}]
    assert attach_context(blocks, tables) == 1 and tables[0]["preamble"][0]["basis"] == "caption"


# --- an answer written from the passages -----------------------------------------------------------------------------------
PASSAGE = ("Table 1: Passengers by pier (thousand passengers)\n| Month | North Pier | Share (%) |\n|---|---|---|\n"
           "| January | 392.8 | 41.5 |\n| February | 230.0 | 30.0 |")


@pytest.mark.parametrize(("answer", "expected"), [
    ("North Pier carried 392.8 in January.", "North Pier carried 392.8 thousand passengers in January."),
    ("North Pier carried **392.8** passengers in January.", "North Pier carried **392.8** thousand passengers in January."),
    ("North Pier carried 392.8 thousand passengers.", "North Pier carried 392.8 thousand passengers."),
])
def test_a_missing_unit_is_written_from_the_declaration(answer, expected):
    out, _added, wrong = verification.check_stated_units("How many in January?", answer, [PASSAGE])
    assert out == expected and not wrong


def test_a_wrong_unit_is_reported_and_a_percent_or_uncaptioned_figure_is_left_alone():
    _out, _added, wrong = verification.check_stated_units("January?", "North Pier handled 392.8 thousand flights.", [PASSAGE])
    assert wrong and "passengers" in wrong[0]
    assert verification.check_stated_units("Share?", "The share was 41.5%.", [PASSAGE])[0] == "The share was 41.5%."
    bare = "| Month | North Pier |\n|---|---|\n| January | 392.8 |"
    assert verification.check_stated_units("January?", "It was 392.8.", [bare])[1] == []


def test_a_wrong_scale_and_a_double_applied_conversion_are_caught():
    assert verification.check_scale_agreement(["It carried 392.8 million passengers."], [PASSAGE])
    # multiplying by the scale and keeping the scale word: the figure is in no cited passage, so nothing supports it
    out, added, _wrong = verification.check_stated_units("January?", "It carried 392,800 thousand passengers.", [PASSAGE])
    assert not added and out.endswith("392,800 thousand passengers.")
    record = quantity("392.8", "thousands passengers")
    assert record["normalized_value"] == "392800.0" and record["displayed_value"] == "392.8"
    assert display_unit("thousands passengers") == "thousand passengers" and display_unit("GBP thousands") == "GBP thousands"


def test_a_currency_that_contradicts_the_table_is_reported():
    passage = "Table 3: Revenue (GBP thousands)\n| Unit | Revenue |\n|---|---|\n| Derby | 2,670 |"
    assert verification.check_stated_units("Derby?", "Derby earned USD 2,670.", [passage])[2]
    assert verification.check_stated_units("Derby?", "Derby earned £2,670.", [passage])[0] == "Derby earned £2,670 thousand."


def _result(**over):
    base = dict(question="How many days of paid leave does each employee receive?", abstained=False,
                answer="Every employee receives 18 days of paid leave. [h.pdf #chk_1]", citations=["c"], ambiguity=None,
                completeness=None, abstention_reason=None,
                table_query={"status": "fallback", "contract": {"numeric": True, "prose_only": True}},
                answer_checks={"violations": [], "checked": {"numeric_support": True}})
    return SimpleNamespace(**{**base, **over})


def test_a_figure_quoted_from_prose_after_the_table_route_declined_is_complete():
    assert classify(_result()) == AnswerOutcome.COMPLETE
    assert classify(_result(question="What is the total leave of all employees?")) == AnswerOutcome.PARTIAL
    assert classify(_result(table_query={"status": "fallback", "contract": {"numeric": True}})) == AnswerOutcome.PARTIAL
    assert classify(_result(answer_checks={"violations": [{"code": "x"}], "checked": {}})) == AnswerOutcome.PARTIAL


@pytest.mark.parametrize("answer", ["Libraries in March: 208 thousand [a.pdf #chk_1].", "Libraries in March: GBP 208 thousand [a.pdf #chk_1]."])
def test_a_scale_word_is_not_a_figure_even_when_the_table_holds_that_number(answer):
    from docket.intelligence.query import citation_audit

    text = "Table 1: Net expenditure by month (GBP thousands)\n| Service | Mar |\n|---|---|\n| Libraries | 208 |\n| ICT | 1,000 |"
    passage = SimpleNamespace(chunk_id="chk_1", text=text, citation_label="[a.pdf #chk_1]", evidence_version_id="v",
                              source_display_name="a.pdf", location=None, section=None)
    record = citation_audit.audit(answer, [passage], allowed_version_ids=None, unresolved=[], question="What is the March Libraries figure?")
    assert record["violations"] == []
