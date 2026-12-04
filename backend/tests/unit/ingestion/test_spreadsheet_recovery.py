"""Spreadsheet recovery: report-style sheets (title rows, merged two-row headings, footnotes), routing of
questions that name tabular data by kind or file-name words, and row context in min/max answers.

Every fixture is synthetic; no model is called. Expected figures are worked out in the comments."""

from __future__ import annotations

import csv
from types import SimpleNamespace

import openpyxl
import pytest
from docket.core.config import Settings
from docket.infra.parsing.structure_tabular import extract_workbook
from docket.infra.parsing.xlsx_wrapper import XlsxParser
from docket.services.query import unified
from docket.services.structure.reader import StructureReader
from docket.services.tables.answer import render
from docket.services.tables.engine import TableEngine
from docket.services.tables.errors import Refusal
from docket.services.tables.question import check_plan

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
    from docket.services.tables.question import check_only_table

    for name, rows in (("population.csv", [["Country", "Year", "Value"], ["India", "2010", "1243"]]),
                       ("gdp.csv", [["Country", "Year", "Value"], ["India", "2010", "1675"]])):
        with open(lib.folder / name, "w", newline="", encoding="utf-8") as stream:
            csv.writer(stream).writerows(rows)
    versions = lib.ingest()
    records = lib.engine.records(versions)
    by_name = {r["identity"]["file_name"]: (v, r, r["tables"][0]) for v, r in records.items()}
    from docket.services.tables.plan import parse_plan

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
