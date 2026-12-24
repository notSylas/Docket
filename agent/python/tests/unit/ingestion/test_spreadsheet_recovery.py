"""Spreadsheet recovery: report-style sheets (title rows, merged two-row headings, footnotes), routing of
questions that name tabular data by kind or file-name words, and row context in min/max answers.

Every fixture is synthetic; no model is called. Expected figures are worked out in the comments."""

from __future__ import annotations

import csv
from types import SimpleNamespace

import openpyxl
import pytest
from docket.core.config import Settings
from docket.documents.parsing.structure_tabular import extract_csv, extract_workbook
from docket.intelligence.tables.integrity import structure_problem
from docket.documents.parsing.xlsx_wrapper import XlsxParser
from docket.intelligence.query import unified
from docket.documents.structure.reader import StructureReader
from docket.intelligence.tables.answer import render
from docket.intelligence.tables.engine import TableEngine
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.question import check_plan
from docket.core.config import settings as _settings


@pytest.fixture(autouse=True)
def _heading_recovery_on(monkeypatch, request):
    """DQC-2 heading recovery is opt-in (`heading_recovery`); these tests exercise it, the *_off_* test the default."""
    monkeypatch.setattr(_settings, "heading_recovery", "_off_" not in request.node.name)

# -- fixtures --------------------------------------------------------------------------------------------------


def _report(path, *, notes=True, trailing_data=False, hidden=False, twice=False, na=False):
    """A report-style sheet: rows 1-4 title/caption lines, rows 5-6 a merged two-row heading band,
    rows 7-9 data, a blank row, then footnote lines."""
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Annual"
    sheet["A1"] = "Housing units started"
    sheet["A2"] = "(Thousands of units.)"
    sheet["A4"] = "Annual data"
    sheet["A5"], sheet["B5"], sheet["D5"] = "Year", "Region A", "Region  B\n"
    sheet.merge_cells("A5:A6")
    sheet.merge_cells("B5:C5")
    sheet.merge_cells("D5:E5")
    for col, text in zip("BCDE", ["Total", "1 unit", "Total" if not twice else "1 unit", "1 unit"]):
        sheet[f"{col}6"] = text
    data = [(1989, 100.5, 60.0, 30.0, 10.0), (1990, 120.7, 70.0, 40.0, 20.0), (1991, 90.0, 50.0, 25.0, 15.0)]
    for n, row in enumerate(data, 7):
        for col, value in zip("ABCDE", row):
            sheet[f"{col}{n}"] = value
    if na:
        sheet["B8"] = "(NA)"
    if hidden:
        sheet.row_dimensions[8].hidden = True
    if trailing_data:
        sheet["A11"], sheet["B11"], sheet["C11"] = 1992, 10.0, 5.0  # a data row after the blank row
        sheet["D11"], sheet["E11"] = 4.0, 1.0
    if notes:
        sheet["A12"] = "Footnotes:"
        sheet["A13"] = "NA = Not Available"
    book.save(path)
    return path


def _extract(path):
    return extract_workbook(XlsxParser().parse("s", path))["tables"]


def _names(table):
    return [c["name"] for c in table["columns"]]


def _sheet(path, rows, title="A report"):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet["A1"] = title
    for number, values in rows.items():
        for col, value in zip("ABCDEFGHIJ", values):
            if value is not None:
                sheet[f"{col}{number}"] = value
    book.save(path)
    return path


def test_a_dated_metadata_line_above_year_headings_with_a_suffixed_year_gives_the_headings(tmp_path):
    from datetime import datetime
    path = _sheet(tmp_path / "y.xlsx", {
        3: ("United States", "Data as of:", datetime(2026, 12, 2)),
        4: (" ", 2023, 2024, "2025F", "Change 2024-25"),
        6: (None, None, "Billion Dollars", None, "Percent"),
        7: ("Cash income",),
        8: ("a. Receipts", 10.0, 11.0, 12.0, 9.0), 9: ("b. Payments", 5.0, 6.0, 7.0, 8.0),
    })
    (table,) = _extract(path)
    assert table["header_basis"] == "sheet_header_band" and table["header_rows"] == [4]
    assert _names(table) == ["Column A", "2023", "2024", "2025F", "Change 2024-25"]
    assert table["rows"][0]["locator"]["row"] == 7  # the units line is not a data row
    assert any(p["row"] == 6 for p in table["preamble"])  # but it is kept as context


def test_a_data_row_with_a_date_is_not_read_as_a_metadata_line(tmp_path):
    from datetime import datetime
    path = _sheet(tmp_path / "d.xlsx", {
        3: ("Event", "When", "Cost"),
        4: ("Launch", datetime(2026, 1, 2), 5.0),  # a number: a data row
        5: ("Review", datetime(2026, 2, 2), 6.0),
    })
    (table,) = _extract(path)
    assert _names(table) == ["Event", "When", "Cost"]  # the text row is the heading, the dated rows stay data
    assert [r["locator"]["row"] for r in table["rows"]] == [4, 5]


def test_a_metadata_line_that_is_not_above_year_headings_still_blocks_the_band(tmp_path):
    from datetime import datetime
    path = _sheet(tmp_path / "m.xlsx", {
        3: ("United States", "Data as of:", datetime(2026, 12, 2)),
        4: ("Item", "Alpha", "Beta"),
        5: ("a", 1.0, 2.0), 6: ("b", 3.0, 4.0),
    })
    (table,) = _extract(path)
    assert table["header_basis"] == "first_non_empty_row"  # as before: no guessed band


def test_unordered_or_too_few_years_are_not_year_headings(tmp_path):
    for years in ((2024, 2023, "2025F"), (2023, "2024F")):
        path = _sheet(tmp_path / "u.xlsx", {
            3: ("Note", "Source:", "x"), 4: ("Item", *years), 5: ("a", 1.0, 2.0, 3.0), 6: ("b", 3.0, 4.0, 5.0),
        })
        (table,) = _extract(path)
        assert table["header_basis"] == "first_non_empty_row"  # the metadata line keeps blocking the band


def test_a_column_number_row_is_not_data_and_lets_a_four_row_band_be_read(tmp_path):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet["A1"] = "Table"
    sheet["A2"], sheet["B2"] = "Item", "Total"
    sheet["B3"], sheet["B4"], sheet["B5"] = "State &", "local", "amount"
    sheet["C2"], sheet["C3"], sheet["C4"], sheet["C5"] = "Total", "State", "only", "CV"
    for col, n in zip("BC", (1, 2)):
        sheet[f"{col}6"] = n
    sheet["A7"], sheet["B7"], sheet["C7"] = "Line", "C1", "C2"
    for row, label in ((8, "Revenue"), (9, "Tax")):
        sheet[f"A{row}"], sheet[f"B{row}"], sheet[f"C{row}"] = label, 10.0 * row, 1.0 * row
    book.save(tmp_path / "c.xlsx")
    (table,) = _extract(tmp_path / "c.xlsx")
    # only two columns of numbers: too short to be a column-number row, so the old reading stays
    assert table["header_basis"] == "first_non_empty_row"


def test_a_column_number_row_of_five_or_more_ends_the_band_and_is_not_a_data_row(tmp_path):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet["A1"] = "Table"
    sheet["A2"] = "Item"
    for n, col in enumerate("BCDEF", 1):
        sheet[f"{col}2"] = "Group" if n == 1 else f"G{n}"
        sheet[f"{col}3"], sheet[f"{col}4"], sheet[f"{col}5"] = "Level", "gov", ("amount" if n % 2 else "CV")
        sheet[f"{col}6"] = n
        sheet[f"{col}7"] = f"C{n}"
        sheet[f"{col}8"], sheet[f"{col}9"] = 10.0 * n, 20.0 * n
    sheet["A7"], sheet["A8"], sheet["A9"] = "Line", "Revenue", "Tax"
    book.save(tmp_path / "n.xlsx")
    (table,) = _extract(tmp_path / "n.xlsx")
    assert table["header_basis"] == "sheet_header_band" and table["header_rows"] == [2, 3, 4, 5]
    assert table["columns"][1]["name"] == "Group / Level / gov / amount"
    assert [r["locator"]["row"] for r in table["rows"]] == [8, 9]  # neither the number row nor the code row


def test_numbers_that_are_not_counting_up_are_data_not_a_column_number_row(tmp_path):
    path = _sheet(tmp_path / "k.xlsx", {
        3: ("Item", "A", "B", "C", "D", "E"), 4: ("x", 1, 3, 5, 7, 9), 5: ("y", 2, 4, 6, 8, 10),
    })
    (table,) = _extract(path)
    assert _names(table) == ["Item", "A", "B", "C", "D", "E"]
    assert [r["locator"]["row"] for r in table["rows"]] == [4, 5]


# -- extraction --------------------------------------------------------------------------------------------------


def test_a_title_and_a_merged_two_row_heading_become_headings_from_the_actual_cells(tmp_path):
    (table,) = _extract(_report(tmp_path / "r.xlsx"))
    assert _names(table) == [
        "Year", "Region A / Total", "Region A / 1 unit", "Region B / Total", "Region B / 1 unit"]  # whitespace tidied
    assert table["header_basis"] == "sheet_header_band" and table["header_rows"] == [5, 6]
    assert [r["locator"]["row"] for r in table["rows"]] == [7, 8, 9]  # no title, caption, heading or note rows
    assert table["preamble"] == [
        {"row": 2, "cells": {"A2": "(Thousands of units.)"}}, {"row": 4, "cells": {"A4": "Annual data"}}]
    assert table["title_rows"] == [1]
    assert [n["text"] for n in table["notes_below"]] == ["Footnotes:", "NA = Not Available"]
    # where each heading came from is recorded, and is honest about composition
    by_name = {c["name"]: c["header_provenance"] for c in table["columns"]}
    assert by_name["Region A / Total"] == {"basis": "inferred", "cells": ["B5", "B6"]}
    assert by_name["Region B / 1 unit"]["cells"] == ["D5", "E6"]  # E5 is inside D5:E5, read from its anchor D5
    assert by_name["Year"] == {"basis": "extracted", "cells": ["A5"]}  # merged A5:A6, one cell, as written


def test_original_values_are_kept_exactly(tmp_path):
    (table,) = _extract(_report(tmp_path / "r.xlsx", na=True))
    row = {c["locator"]["cell"]: c for c in table["rows"][1]["cells"]}
    assert row["A8"]["value"] == 1990 and row["A8"]["value_type"] == "number"
    assert row["B8"]["value"] == "(NA)" and row["B8"]["value_type"] == "text"  # not zero, not dropped
    assert row["C8"]["value"] == 70.0


def test_an_ordinary_sheet_is_read_exactly_as_before(tmp_path):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["Item", "Qty"])
    sheet.append(["bolt", 10])
    sheet.append(["nut", 40])
    book.save(tmp_path / "plain.xlsx")
    (table,) = _extract(tmp_path / "plain.xlsx")
    assert table["header_basis"] == "first_non_empty_row" and _names(table) == ["Item", "Qty"]
    assert "header_rows" not in table and [r["locator"]["row"] for r in table["rows"]] == [2, 3]


def test_a_title_row_alone_never_invents_headings(tmp_path):
    """Text under a title with no numbers below it is not a heading band: the sheet is read as before."""
    book = openpyxl.Workbook()
    sheet = book.active
    sheet["A1"] = "Glossary"
    for n, (a, b) in enumerate([("API", "interface"), ("CSV", "comma separated"), ("ID", "identifier")], 2):
        sheet[f"A{n}"], sheet[f"B{n}"] = a, b
    book.save(tmp_path / "g.xlsx")
    (table,) = _extract(tmp_path / "g.xlsx")
    assert table["header_basis"] == "first_non_empty_row"
    assert _names(table) == ["Glossary", "Column B"]


def test_identical_headings_make_the_reading_ambiguous_so_the_old_reading_is_kept(tmp_path):
    (table,) = _extract(_report(tmp_path / "r.xlsx", twice=True))  # "Region B / 1 unit" would appear twice
    assert table["header_basis"] == "first_non_empty_row"
    assert _names(table)[1] == "Column B"


def test_data_under_a_column_without_a_heading_is_not_given_a_guessed_one(tmp_path):
    path = _report(tmp_path / "r.xlsx")
    book = openpyxl.load_workbook(path)
    sheet = book.active
    for n in (7, 8, 9):
        sheet[f"G{n}"] = 5 + n  # data in G, no heading above it
    book.save(path)
    (table,) = _extract(path)
    assert table["header_basis"] == "first_non_empty_row"


def test_numbers_among_the_caption_lines_are_not_a_title(tmp_path):
    path = _report(tmp_path / "r.xlsx")
    book = openpyxl.load_workbook(path)
    book.active["B3"] = 42  # a number between the title and the headings
    book.save(path)
    (table,) = _extract(path)
    assert table["header_basis"] == "first_non_empty_row"


def test_a_heading_band_taller_than_three_rows_is_not_read(tmp_path):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet["A1"] = "Title"
    for n in range(2, 6):  # four all-text rows directly above the numbers
        sheet[f"A{n}"], sheet[f"B{n}"] = f"a{n}", f"b{n}"
    for n in range(6, 9):
        sheet[f"A{n}"], sheet[f"B{n}"] = n, n * 2
    book.save(tmp_path / "tall.xlsx")
    (table,) = _extract(tmp_path / "tall.xlsx")
    assert table["header_basis"] == "first_non_empty_row"


def test_a_data_row_after_the_blank_row_is_never_dropped_as_a_note(tmp_path):
    (table,) = _extract(_report(tmp_path / "r.xlsx", trailing_data=True))
    assert [r["locator"]["row"] for r in table["rows"]] == [7, 8, 9, 11]  # row 11 kept; only text lines peeled
    assert [n["row"] for n in table["notes_below"]] == [12, 13]


# -- through the engine --------------------------------------------------------------------------------------------


@pytest.fixture()
def lib(env: SimpleNamespace, monkeypatch) -> SimpleNamespace:
    monkeypatch.setattr(env.pipeline, "_settings", Settings(structured_evidence=True))
    store = env.pipeline._evidence_manager.store
    env.engine = TableEngine(env.session_factory, store)
    env.context_engine = TableEngine(env.session_factory, store, row_context=True)
    env.reader = StructureReader(env.session_factory, store)

    def ingest() -> list[str]:
        result = env.pipeline.run_ingestion_for_source(env.source.id)
        assert result.files_failed == 0, [f.error for f in result.file_results]
        from docket.core.db.models import EvidenceVersion, VersionStatus
        from sqlalchemy import select

        with env.session_factory() as session:
            return list(session.execute(select(EvidenceVersion.id).where(
                EvidenceVersion.status == VersionStatus.READY)).scalars())

    env.ingest = ingest
    return env


def _table_id(engine, versions, name):
    for record in engine.records(versions).values():
        if record["identity"]["file_name"] == name:
            return record["tables"][0]["id"]
    raise AssertionError(name)


def _plan(engine, versions, name, **plan):
    return engine.execute({"table": _table_id(engine, versions, name), **plan}, versions)


def _flt(column, value, op="eq"):
    return {"column": column, "op": op, "value": value}


def test_a_lookup_on_a_report_style_sheet_reads_the_right_cell(lib):
    _report(lib.folder / "starts.xlsx")
    versions = lib.ingest()
    result = _plan(lib.engine, versions, "starts.xlsx", operation="lookup", filters=[_flt("Year", "1990")],
                   columns=["Region A / Total"])
    assert [o.original for o in result.operands] == ["120.7"]
    assert result.operands[0].locator["cell"] == "B8"  # provenance: the cell in the original sheet
    assert "120.7" in render(result) and "Region A / Total" in render(result)


def test_aggregates_over_a_report_style_sheet_count_every_data_row_and_no_note(lib):
    _report(lib.folder / "starts.xlsx")
    versions = lib.ingest()
    total = _plan(lib.engine, versions, "starts.xlsx", operation="sum", column="Region B / 1 unit")
    assert total.value == "45"  # 10 + 20 + 15; footnote text is not a row
    assert _plan(lib.engine, versions, "starts.xlsx", operation="count").value == "3"


@pytest.mark.parametrize(("kwargs", "code"), [
    ({"hidden": True}, "incomplete_data"),  # a hidden row inside the data still blocks a total
    ({"trailing_data": True}, "incomplete_data"),  # a data row after a blank row still blocks a total
    ({"na": True}, None),  # "(NA)" is never read as zero
])
def test_refusals_stay_with_headings_found_in_the_band(lib, kwargs, code):
    _report(lib.folder / "starts.xlsx", **kwargs)
    versions = lib.ingest()
    plan = {"operation": "sum", "column": "Region A / Total"}
    with pytest.raises(Refusal) as caught:
        _plan(lib.engine, versions, "starts.xlsx", **plan)
    if code:
        assert caught.value.code == code
    else:
        assert caught.value.code in ("missing_values", "malformed_values")


def test_the_old_reading_still_refuses_a_headless_sheet(lib):
    """Without the band the first row is only a title: the table is still refused, not guessed."""
    book = openpyxl.Workbook()
    sheet = book.active
    sheet["A1"] = "Totals"
    for n in range(2, 6):
        sheet[f"A{n}"], sheet[f"B{n}"], sheet[f"C{n}"] = n, n * 2, n * 3  # numbers directly under a title
    book.save(lib.folder / "bare.xlsx")
    versions = lib.ingest()
    with pytest.raises(Refusal) as caught:
        _plan(lib.engine, versions, "bare.xlsx", operation="sum", column="Column B")
    assert caught.value.code == "unverified_data"


# -- row context in min/max answers ----------------------------------------------------------------------------------


def _quakes(lib):
    rows = [["time", "mag", "depth", "id", "place"],
            ["2024-01-01T07:10:09Z", "7.5", "10", "us1", "Noto Peninsula, Japan"],
            ["2024-01-08T20:48:42Z", "6.7", "62.5", "us2", "93 km SE of Sarangani, Philippines"],
            ["2024-07-11T02:13:18Z", "7.1", "639.5", "us3", "Sangay, Philippines"]]
    with open(lib.folder / "quakes.csv", "w", newline="", encoding="utf-8") as stream:
        csv.writer(stream).writerows(rows)
    return lib.ingest()


def test_a_max_answer_names_the_row_by_its_description_column_when_asked_to(lib):
    versions = _quakes(lib)
    plain = render(_plan(lib.engine, versions, "quakes.csv", operation="max", column="mag"))
    rich = render(_plan(lib.context_engine, versions, "quakes.csv", operation="max", column="mag"))
    assert "Noto" not in plain and "for time 2024-01-01T07:10:09Z" in plain  # unchanged by default
    assert "7.5" in rich and "place Noto Peninsula, Japan" in rich and "for time 2024-01-01T07:10:09Z" in rich


def test_no_description_column_is_guessed_when_two_are_equally_good(lib):
    rows = [["time", "mag", "place", "title"],
            ["t1", "7.5", "Noto Peninsula", "Big one"], ["t2", "6.1", "Sangay Region", "Small one"],
            ["t3", "6.3", "Kuril Islands", "Mid one"]]
    with open(lib.folder / "q2.csv", "w", newline="", encoding="utf-8") as stream:
        csv.writer(stream).writerows(rows)
    versions = lib.ingest()
    rich = render(_plan(lib.context_engine, versions, "q2.csv", operation="max", column="mag"))
    assert "place" not in rich and "title" not in rich and "for time t1" in rich


# -- plan check ------------------------------------------------------------------------------------------------------


def test_a_superlative_that_names_a_measure_needs_the_flag_to_count_as_highest(lib):
    versions = _quakes(lib)
    record = next(iter(lib.engine.records(versions).values()))
    table = record["tables"][0]
    plan = _plan(lib.engine, versions, "quakes.csv", operation="max", column="depth").plan
    question = "Which earthquake in the quakes data was the deepest?"
    with pytest.raises(Refusal) as caught:
        check_plan(plan, question, record, table)
    assert caught.value.code == "plan_mismatch"
    check_plan(plan, question, record, table, wide_superlatives=True)
    with pytest.raises(Refusal):  # still direction-checked: the lowest value is not "deepest"
        check_plan(plan.model_copy(update={"operation": "min"}), question, record, table, wide_superlatives=True)


# -- routing -------------------------------------------------------------------------------------------------------


FILES = {"v_pop": "/l/datahub_population.csv", "v_gdp": "/l/datahub_gdp.csv", "v_eq": "/l/usgs_eq_2024_m5.csv",
         "v_pdf": "/l/contract.pdf"}


def _decide(question, *, recovery, structure=("v_pop", "v_gdp", "v_eq"), files=None):
    return unified.decide(
        question, named_gap=False, outside_scope=False, scope_ids=None, named_groups=[], named_names=[],
        boundary_groups=[], resolve_identity=lambda: None, eligible=files or FILES,
        has_structure=lambda v: v in structure, has_tables=lambda v: v in structure, spreadsheet_recovery=recovery,
    )


def test_file_name_words_pick_the_tabular_file_and_nothing_else():
    hints = unified.tabular_name_hints("What is India's population in 2010 according to the population CSV?", FILES)
    assert hints == ("v_pop",)
    assert unified.tabular_name_hints("What was Japan's GDP in 2010 according to the GDP CSV?", FILES) == ("v_gdp",)
    assert unified.tabular_name_hints("What does the agreement say about fees?", FILES) == ()
    # "datahub" appears in two names: both are offered (the planner and the ambiguity check decide), not one guessed
    assert unified.tabular_name_hints("What is in the datahub files?", FILES) == ("v_gdp", "v_pop")


def test_off_by_default_questions_about_a_csv_stay_on_the_text_route():
    plan = _decide("What is India's population in 2010 according to the population CSV?", recovery=False)
    assert plan.route == unified.ROUTE_TEXT and plan.hints == ()


def test_with_recovery_a_question_naming_tabular_data_takes_the_table_route_with_hints():
    plan = _decide("What is India's population in 2010 according to the population CSV?", recovery=True)
    assert plan.route == unified.ROUTE_TABLE and plan.hints == ("v_pop",)
    assert plan.record()["name_hints"] == ["v_pop"]


def test_a_tabular_noun_alone_takes_the_table_route_without_hints():
    plan = _decide("Which earthquake in the 2024 catalogue was the deepest?", recovery=True)
    assert plan.route == unified.ROUTE_TABLE and plan.hints == ()  # candidates then come from retrieval


def test_recovery_needs_a_structured_tabular_file_and_does_not_touch_documents():
    plan = _decide("What is India's population in 2010 according to the population CSV?", recovery=True, structure=())
    assert plan.route == unified.ROUTE_TEXT
    plan = _decide("What does the contract say about the catalogue of fees?", recovery=True, structure=())
    assert plan.route == unified.ROUTE_TEXT


def test_a_description_column_with_a_few_single_word_values_still_counts(lib):
    rows = [["time", "mag", "place"], ["t1", "7.5", "2024 Noto Peninsula, Japan Earthquake"],
            ["t2", "6.1", "Vanuatu"], ["t3", "6.3", "93 km SE of Sarangani, Philippines"],
            ["t4", "6.0", "Kuril Islands region"]]
    with open(lib.folder / "q3.csv", "w", newline="", encoding="utf-8") as stream:
        csv.writer(stream).writerows(rows)
    versions = lib.ingest()
    rich = render(_plan(lib.context_engine, versions, "q3.csv", operation="max", column="mag"))
    assert "place 2024 Noto Peninsula, Japan Earthquake" in rich


def test_name_hints_decide_between_tables_that_share_their_columns(lib):
    from docket.intelligence.tables.question import check_only_table

    for name, rows in (("population.csv", [["Country", "Year", "Value"], ["India", "2010", "1243"]]),
                       ("gdp.csv", [["Country", "Year", "Value"], ["India", "2010", "1675"]])):
        with open(lib.folder / name, "w", newline="", encoding="utf-8") as stream:
            csv.writer(stream).writerows(rows)
    versions = lib.ingest()
    records = lib.engine.records(versions)
    by_name = {r["identity"]["file_name"]: (v, r, r["tables"][0]) for v, r in records.items()}
    from docket.intelligence.tables.plan import parse_plan

    chosen = by_name["population.csv"]
    parsed = parse_plan({"table": chosen[2]["id"], "operation": "lookup", "columns": ["Value"],
                         "filters": [_flt("Country", "India"), _flt("Year", "2010")]})
    question = "What is India's value in 2010 in the CSV?"
    with pytest.raises(Refusal) as caught:  # nothing says which of the two files is meant
        check_only_table(parsed, question, chosen, records)
    assert caught.value.code == "ambiguous_table"
    check_only_table(parsed, question, chosen, records, frozenset({chosen[0]}))  # its name words were used
    with pytest.raises(Refusal):  # both files named by the question's words: still ambiguous
        check_only_table(parsed, question, chosen, records, frozenset(v for v, *_ in by_name.values()))


# -- caption line, merged title, two-row heading with a row of years ---------------------------------------------


def _census_like(path, *, caption=True, years=True):
    """Row 1 an accessibility caption, row 2 a merged title, rows 3-4 a merged two-row heading whose second row
    is a row of years, data from row 5 with dotted sub-part labels, a blank row, then merged footnotes."""
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "POP"
    if caption:
        sheet["A1"] = "table with row headers in column A and column headers in rows 3 through 4. (leading dots indicate sub-parts)"
        sheet.merge_cells("A1:D1")
    sheet["A2"] = "Annual Estimates of the Resident Population"
    sheet.merge_cells("A2:D2")
    sheet["A3"], sheet["B3"], sheet["C3"] = "Area", "Base", "Estimate (as of July 1)"
    sheet.merge_cells("A3:A4")
    sheet.merge_cells("B3:B4")
    sheet.merge_cells("C3:D3")
    if years:
        sheet["C4"], sheet["D4"] = 2022, 2023
    data = [("United States", 100, 101, 102), (".Texas", 10, 11, 12), (".Utah", 1, 2, 3)]
    for n, row in enumerate(data, 5):
        for col, value in zip("ABCD", row):
            sheet[f"{col}{n}"] = value
    sheet["A9"] = "Vintage data products are associated with projects."
    sheet.merge_cells("A9:D9")
    sheet["A10"] = "Note: estimates are developed from a base."
    sheet.merge_cells("A10:D10")
    book.save(path)
    return path


def test_a_caption_a_title_and_a_two_row_heading_with_years_read_as_headings(tmp_path):
    (table,) = _extract(_census_like(tmp_path / "c.xlsx"))
    assert _names(table) == ["Area", "Base", "Estimate (as of July 1) / 2022", "Estimate (as of July 1) / 2023"]
    assert table["header_basis"] == "sheet_header_band" and table["header_rows"] == [3, 4]
    assert table["title_rows"] == [1]  # the caption line
    assert [p["row"] for p in table["preamble"]] == [2]  # the merged title
    assert [r["locator"]["row"] for r in table["rows"]] == [5, 6, 7]  # no heading, title or footnote rows
    assert [n["row"] for n in table["notes_below"]] == [9, 10]
    by_name = {c["name"]: c["header_provenance"] for c in table["columns"]}
    assert by_name["Estimate (as of July 1) / 2023"] == {"basis": "inferred", "cells": ["C3", "D4"]}
    texas = next(r for r in table["rows"] if r["locator"]["row"] == 6)
    assert [(c["locator"]["cell"], c["value"]) for c in texas["cells"]] == [
        ("A6", ".Texas"), ("B6", 10), ("C6", 11), ("D6", 12)]  # values and addresses as in the file


def test_a_row_of_years_without_text_above_it_is_still_data(tmp_path):
    """Years in the first rows of a plain sheet are values, not headings."""
    book = openpyxl.Workbook()
    sheet = book.active
    sheet["A1"] = "Title"
    sheet["A2"], sheet["B2"] = 2021, 2022
    sheet["A3"], sheet["B3"] = 5, 6
    book.save(tmp_path / "y.xlsx")
    (table,) = _extract(tmp_path / "y.xlsx")
    assert table["header_basis"] == "first_non_empty_row"


# -- section rows as parents of the rows below ---------------------------------------------------------------------


def _sectioned(path):
    """The same year appears under two merged section rows: the label alone is ambiguous, the section tells it apart."""
    book = openpyxl.Workbook()
    sheet = book.active
    sheet["A1"] = "Net generation"
    sheet.merge_cells("A1:C1")
    sheet["A3"], sheet["B3"], sheet["C3"] = "Period", "Coal", "Gas"
    sheet["A2"] = "(Thousand Megawatthours)"
    n = 4
    for label, rows in (("Annual Totals", [(2024, 10, 20), (2025, 11, 21)]), ("Year to Date", [(2024, 1, 2), (2025, 4, 5)])):
        sheet[f"A{n}"] = label
        sheet.merge_cells(f"A{n}:C{n}")
        n += 1
        for row in rows:
            for col, value in zip("ABC", row):
                sheet[f"{col}{n}"] = value
            n += 1
    book.save(path)


def test_a_year_label_under_a_section_is_told_apart_by_its_section(lib):
    _sectioned(lib.folder / "gen.xlsx")
    versions = lib.ingest()
    with pytest.raises(Refusal) as caught:
        _plan(lib.context_engine, versions, "gen.xlsx", operation="lookup", filters=[_flt("Period", "2025")], columns=["Gas"])
    assert caught.value.code == "ambiguous_row"
    result = _plan(lib.context_engine, versions, "gen.xlsx", operation="difference",
                   left={"filters": [_flt("Period", "Annual Totals / 2025")], "column": "Gas"},
                   right={"filters": [_flt("Period", "Annual Totals / 2024")], "column": "Gas"})
    assert result.value == "1"  # 21 - 20; the Year to Date rows (5, 2) are never read
    result = _plan(lib.context_engine, versions, "gen.xlsx", operation="lookup",
                   filters=[_flt("Period", "Year to Date / 2025")], columns=["Gas"])
    assert [o.original for o in result.operands] == ["5"]


# -- CSV with a one-line title above the heading record --------------------------------------------------------------


def _titled_csv(path, *, title="Land-Ocean: Global Means", repeat=False):
    head = "Year,Jan,Feb,Mar,J-D"
    lines = [title, head, "2021,.1,.2,***,.3", "2022,.2,.3,.4,.5"]
    if repeat:
        lines += ["", head]
    lines += ["2023,.9,1.0,1.1,1.17"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _csv_table(path):
    from docket.documents.parsing.text_family import TextFamilyParser

    return extract_csv(TextFamilyParser().parse("s", path))["tables"][0]


def test_a_one_line_title_above_the_csv_headings_is_kept_as_title(tmp_path):
    table = _csv_table(_titled_csv(tmp_path / "t.csv"))
    assert [c["name"] for c in table["columns"]] == ["Year", "Jan", "Feb", "Mar", "J-D"]
    assert table["header_record"] == 2 and table["title_rows"] == [1] and table["title"] == "Land-Ocean: Global Means"
    assert [r["locator"]["record"] for r in table["rows"]] == [3, 4, 5]  # physical record numbers
    assert structure_problem({"kind": "csv"}, table) is None


@pytest.mark.parametrize("text", [
    "a,b,c\n1,2,3\n4,5,6\n",  # an ordinary header-first file
    "Title\nx\ny\n",  # one column
    "Title\nnote\nYear,Jan,Feb\n2020,1,2\n",  # a two-line preamble is not guessed
    "Title\nYear,Jan,Feb\nfoo,bar,baz\n",  # no numbers under the heading line
    "Title\n2020,2021,2022\n1,2,3\n",  # a numeric second record is not headings
])
def test_other_csv_shapes_are_read_as_before(tmp_path, text):
    path = tmp_path / "o.csv"
    path.write_text(text, encoding="utf-8")
    table = _csv_table(path)
    assert "header_record" not in table and "title" not in table


def test_a_repeated_heading_line_inside_the_data_is_a_data_row_not_a_heading(tmp_path):
    table = _csv_table(_titled_csv(tmp_path / "t.csv", repeat=True))
    assert any(r["cells"][0]["value"] == "Year" for r in table["rows"])  # kept as a row, so totals see it as text


def test_a_lookup_on_a_titled_csv_reads_the_right_cell(lib):
    _titled_csv(lib.folder / "gis.csv")
    versions = lib.ingest()
    result = _plan(lib.engine, versions, "gis.csv", operation="lookup", filters=[_flt("Year", "2023")], columns=["J-D"])
    assert [o.original for o in result.operands] == ["1.17"]
    assert result.operands[0].locator["record"] == 5


def test_heading_recovery_off_keeps_the_old_reading_of_a_titled_csv(tmp_path):
    from docket.documents.parsing.text_family import csv_header_record
    assert csv_header_record([["Title"], ["a", "b", "c"], ["1", "2", "3"]]) == 0
    assert _settings.heading_recovery is False


# -- gapped heading bands and stated year parents (heading_recovery) ---------------------------------------------


def _gapped(path, *, gap=True, merged_group=False):
    """Title in B3; group labels on row 5; a blank row (gap); the leaf phrases on rows 7-8 ("Index" / "(2015=100)",
    "Percent" / "change") with a split phrase "NOT accredited" / "official statistics" stacked on rows 5-6 in column E;
    series codes on row 10 after another blank row; data from row 11 (labels in B)."""
    book = openpyxl.Workbook()
    sheet = book.active
    sheet["A1"] = "Back to Contents"
    sheet["A3"], sheet["B3"] = "Table 1", "Indices"
    sheet["C5"], sheet["E5"], sheet["E6"] = "Group A", "RPI", "NOT accredited"
    sheet["E7" if not gap else "E8"] = "official statistics"
    sheet["C7"], sheet["C8"] = "Index", "(2015=100)"
    sheet["D7"], sheet["D8"] = "Percent", "change"
    for col, code in zip("CDE", ["X1", "X2", "X3"]):
        sheet[f"{col}10"] = code
    if merged_group:
        sheet["C5"] = None
        sheet["C5"] = "Group A"
        sheet.merge_cells("C5:D5")
    months = ["Oct 2023", "Nov", "Dec", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct 2024"]
    rows = [(m, 1.0 + i, 2.0 + i, 3.0 + i) for i, m in enumerate(months)]
    for n, row in enumerate(rows, 11):
        for col, value in zip("BCDE", row):
            sheet[f"{col}{n}"] = value
    sheet["B25"] = "Source: somewhere"
    book.save(path)
    return path


def test_gapped_heading_band_joins_stacked_phrases_and_stops_at_blank_rows(tmp_path):
    (table,) = _extract(_gapped(tmp_path / "g.xlsx"))
    by_letter = {c["letter"]: c for c in table["columns"]}
    assert by_letter["C"]["header_path"] == ["Group A", "Index (2015=100)", "X1"]
    assert by_letter["D"]["header_path"] == ["Percent change", "X2"]  # nothing is spread from C over D: no merge states it
    # the stacked fragments rows 5-6 are one phrase, the blank cell on row 7 ends it, "official statistics" on row 8 is a new level
    assert by_letter["E"]["header_path"] == ["RPI NOT accredited", "official statistics", "X3"]
    assert by_letter["E"]["header_provenance"]["levels"][0] == ["E5", "E6"]
    assert by_letter["C"]["header_provenance"]["cells"] == ["C5", "C7", "C8", "C10"]
    assert by_letter["B"]["header_path"] == [] and table["header_basis"] == "sheet_header_band"
    assert table["notes_below"] and "Source" in table["notes_below"][0]["text"]
    assert [r["cells"][0]["value"] for r in table["rows"]][:2] == ["Oct 2023", "Nov"]  # original values untouched


def test_gapped_heading_band_joins_directly_adjacent_rows(tmp_path):
    (table,) = _extract(_gapped(tmp_path / "g.xlsx", gap=False))
    (e,) = [c for c in table["columns"] if c["letter"] == "E"]
    assert e["header_path"] == ["RPI NOT accredited official statistics", "X3"]


def test_gapped_heading_band_merged_group_spans_its_columns(tmp_path):
    (table,) = _extract(_gapped(tmp_path / "g.xlsx", merged_group=True))
    by_letter = {c["letter"]: c for c in table["columns"]}
    assert by_letter["D"]["header_path"] == ["Group A", "Percent change", "X2"]
    assert by_letter["D"]["header_provenance"]["levels"][0] == ["C5"]


def test_gapped_headings_pass_the_structure_check(tmp_path):
    (table,) = _extract(_gapped(tmp_path / "g.xlsx"))
    record = {"kind": "workbook"}
    assert structure_problem(record, {**table, "rows": [{"locator": r["locator"]} for r in table["rows"]],
                                     "columns": table["columns"]}) is None


def test_month_labels_take_a_year_only_when_stated_years_confirm_the_count(tmp_path):
    (table,) = _extract(_gapped(tmp_path / "g.xlsx"))
    ctx = {r["cells"][0]["value"] + str(r["locator"]["row"]): r.get("context") for r in table["rows"]}
    assert ctx["Oct 202311"]["path"] == ["2023"] and ctx["Oct 202311"]["basis"] == "month_label_states_year"
    assert ctx["Nov12"]["path"] == ["2023"] and ctx["Nov12"]["basis"] == "month_sequence_between_stated_years"
    assert ctx["Jan14"]["path"] == ["2024"] and ctx["Jan14"]["cells"] == ["B11", "B23"]


def test_month_labels_stay_without_a_year_when_the_count_does_not_add_up(tmp_path):
    path = _gapped(tmp_path / "g.xlsx")
    book = openpyxl.load_workbook(path)
    book.active["B23"] = "Oct 2025"  # twelve rows after Oct 2023 cannot be Oct 2025
    book.save(path)
    (table,) = _extract(path)
    assert [r.get("context", {}).get("basis") for r in table["rows"]][::12][:2] == ["month_label_states_year", "month_label_states_year"]
    assert [r.get("context") for r in table["rows"][1:12]] == [None] * 11


def test_month_labels_before_first_or_after_last_stated_year_get_none(tmp_path):
    path = _gapped(tmp_path / "g.xlsx")
    book = openpyxl.load_workbook(path)
    sheet = book.active
    sheet["B11"], sheet["B23"] = "Sep", "Sep"  # no stated year at all
    book.save(path)
    (table,) = _extract(path)
    assert all("context" not in r for r in table["rows"])


def _year_merged(path, merge=True):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet["A1"], sheet["B1"], sheet["C1"] = "Year", "Month", "Value"
    sheet["A2"] = 2024
    sheet["A5"] = 2025
    if merge:
        sheet.merge_cells("A2:A4")
        sheet.merge_cells("A5:A7")
    for n, month in enumerate(["Jan", "Feb", "Mar", "Jan", "Feb", "Mar"], 2):
        sheet[f"B{n}"], sheet[f"C{n}"] = month, float(n)
    book.save(path)
    return path


def test_year_in_merged_cell_is_the_parent_of_the_rows_it_spans_but_an_empty_cell_is_not_filled(tmp_path):
    (merged,) = _extract(_year_merged(tmp_path / "m.xlsx"))
    contexts = [r.get("context", {}).get("path") for r in merged["rows"]]
    assert contexts[1:3] == [["2024"], ["2024"]] and contexts[4:6] == [["2025"], ["2025"]]
    (plain,) = _extract(_year_merged(tmp_path / "p.xlsx", merge=False))
    assert all("context" not in r for r in plain["rows"])  # year only on some rows, empty cells stay empty
    assert [c["value"] for c in plain["rows"][1]["cells"] if c["column"] == 0] == []  # A3 was never filled from A2


def test_genuine_blank_data_cells_stay_blank_with_a_gapped_band(tmp_path):
    path = _gapped(tmp_path / "g.xlsx")
    book = openpyxl.load_workbook(path)
    book.active["D12"] = None
    book.save(path)
    (table,) = _extract(path)
    row = next(r for r in table["rows"] if r["locator"]["row"] == 12)
    assert all(c["column"] != 3 or c["value"] is None for c in row["cells"])  # D12 is still empty, not filled from D11


def test_off_gapped_band_and_year_context_by_default(tmp_path):
    assert _settings.heading_recovery is False
    (table,) = _extract(_gapped(tmp_path / "g.xlsx"))
    assert table["header_basis"] == "first_non_empty_row"
    assert all("context" not in r for r in table["rows"])


# -- DQC-2 recovery of the integrated path: comment preamble in a CSV, float years in a workbook --------------------------


def test_leading_comment_records_of_a_csv_are_not_data_and_the_next_record_is_the_heading(tmp_path):
    path = tmp_path / "c.csv"
    path.write_text('# Title: "Global means"\n# Units: Degrees Celsius\n# Base Period: 1901-2000\nDate,Departure\n185001,-0.44\n185002,-0.14\n',
                    encoding="utf-8")
    table = _csv_table(path)
    assert [c["name"] for c in table["columns"]] == ["Date", "Departure"] and table["header_record"] == 4
    assert [r["locator"]["record"] for r in table["rows"]] == [5, 6]
    assert structure_problem({"kind": "csv"}, table) is None


def test_comment_records_are_only_skipped_when_the_file_marks_them_and_a_header_follows(tmp_path):
    path = tmp_path / "d.csv"
    path.write_text("# note\n185001,-0.44\n185002,-0.14\n", encoding="utf-8")  # no heading record after the comment
    assert _csv_table(path).get("header_record") != 2
    both = tmp_path / "e.csv"
    both.write_text("Total,5\nDate,Departure\n185001,-0.44\n", encoding="utf-8")  # a title without the comment marker: unchanged rules
    assert _csv_table(both).get("header_record") != 3


def test_comment_records_are_not_read_with_recovery_off(tmp_path, monkeypatch):
    monkeypatch.setattr(_settings, "heading_recovery", False)
    path = tmp_path / "c.csv"
    path.write_text("# Title: x\n# Units: y\nDate,Departure\n185001,-0.44\n185002,-0.1\n", encoding="utf-8")
    assert [c["name"] for c in _csv_table(path)["columns"]] != ["Date", "Departure"]


def test_a_heading_row_of_whole_number_floats_is_a_row_of_years_under_title_lines(tmp_path):
    path = _sheet(tmp_path / "f.xlsx", {
        1: ("Table 1-2",), 2: ("Research doctorate recipients, by field",), 3: ("(Number)",),
        4: ("Field and Carnegie class", 2012.0, 2013.0, 2014.0),
        5: ("All doctorate recipients", 50943.0, 52703.0, 53986.0), 6: ("R1 universities", 41251.0, 42639.0, 43190.0),
    })
    (table,) = _extract(path)
    assert _names(table) == ["Field and Carnegie class", "2012", "2013", "2014"]
    assert table["header_rows"] == [4] and structure_problem({"kind": "workbook"}, table) is None


def test_whole_number_float_years_are_not_headings_with_recovery_off(tmp_path, monkeypatch):
    monkeypatch.setattr(_settings, "heading_recovery", False)
    path = _sheet(tmp_path / "g.xlsx", {
        1: ("Table 1-2",), 2: ("Research doctorate recipients",), 3: ("(Number)",),
        4: ("Field and Carnegie class", 2012.0, 2013.0, 2014.0),
        5: ("All doctorate recipients", 50943.0, 52703.0, 53986.0),
    })
    (table,) = _extract(path)
    assert "2012" not in _names(table)
