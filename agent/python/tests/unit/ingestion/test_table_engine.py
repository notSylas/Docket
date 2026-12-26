"""The deterministic table engine on real CSV and XLSX files, with hand-written
plans. Expected figures are worked out in the comments, not by the engine."""

from __future__ import annotations

import csv
import json
from types import SimpleNamespace

import openpyxl
import pytest

from docket.core.config import Settings
from docket.knowledge.sources.purge import SourcePurgeService
from docket.documents.structure.reader import StructureReader
from docket.intelligence.tables.answer import render
from docket.intelligence.tables.engine import TableEngine
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.plan import parse_plan


@pytest.fixture()
def lib(env: SimpleNamespace, monkeypatch) -> SimpleNamespace:
    monkeypatch.setattr(env.pipeline, "_settings", Settings(structured_evidence=True))
    store = env.pipeline._evidence_manager.store
    env.store = store
    env.engine = TableEngine(env.session_factory, store)
    env.reader = StructureReader(env.session_factory, store)

    def ingest() -> list[str]:
        result = env.pipeline.run_ingestion_for_source(env.source.id)
        assert result.files_failed == 0, [f.error for f in result.file_results]
        from sqlalchemy import select

        from docket.core.db.models import EvidenceVersion, VersionStatus

        with env.session_factory() as session:
            return list(session.execute(select(EvidenceVersion.id).where(
                EvidenceVersion.status == VersionStatus.READY)).scalars())

    env.ingest = ingest
    return env


def _csv(lib, name: str, rows: list[list[str]], delimiter: str = ",") -> None:
    with open(lib.folder / name, "w", newline="", encoding="utf-8") as stream:
        csv.writer(stream, delimiter=delimiter).writerows(rows)


def _table(lib, versions, name: str, sheet: str | None = None) -> str:
    for record in lib.engine.records(versions).values():
        if record["identity"]["file_name"] == name:
            for table in record["tables"]:
                if sheet is None or table.get("sheet") == sheet:
                    return table["id"]
    raise AssertionError(f"no table in {name}")


def _run(lib, versions, name, sheet=None, /, **plan):
    return lib.engine.execute({"table": _table(lib, versions, name, sheet), **plan}, versions)


def _refused(lib, versions, name, sheet=None, /, **plan) -> Refusal:
    with pytest.raises(Refusal) as caught:
        _run(lib, versions, name, sheet, **plan)
    return caught.value


def f(column: str, value: str, op: str = "eq") -> dict:
    return {"column": column, "op": op, "value": value}


def side(key: str, value: str, column: str) -> dict:
    return {"filters": [f(key, value)], "column": column}


ORDERS = [
    ["Order", "Region", "Status", "Units", "Amount (GBP)", "Discount", "Ship date"],
    ["O-1001", "North", "open", "5", "1,250.50", "10%", "2026-01-05"],
    ["O-1002", "North", "closed", "3", "300.25", "5%", "2026-01-20"],
    ["O-1003", "South", "closed", "0", "99.99", "0%", "2026-02-02"],
    ["O-1004", "South", "open", "7", "(45.00)", "2.5%", "2026-02-28"],
    ["O-1005", "East", "open", "2", "1000.00", "0%", "2026-03-15"],
]


@pytest.fixture()
def orders(lib):
    _csv(lib, "orders.csv", ORDERS)
    return lib, lib.ingest()


# -- results ---------------------------------------------------------------------


@pytest.mark.parametrize(("plan", "expected", "unit"), [
    # 1250.50 + 300.25 + 99.99 - 45.00 + 1000.00
    (dict(operation="sum", column="Amount (GBP)"), "2605.74", "GBP"),
    (dict(operation="sum", column="Amount (GBP)", filters=[f("Region", "north")]), "1550.75", "GBP"),
    # (5 + 3 + 0 + 7 + 2) / 5
    (dict(operation="average", column="Units"), "3.4", "no stated unit"),
    (dict(operation="min", column="Amount (GBP)"), "-45.00", "GBP"),
    (dict(operation="max", column="Amount (GBP)"), "1250.50", "GBP"),
    (dict(operation="count", filters=[f("Status", "open")]), "3", None),
    (dict(operation="count"), "5", None),
    # shipped from February: 0 + 7 + 2
    (dict(operation="sum", column="Units", filters=[f("Ship date", "2026-02-01", "gte")]), "9", "no stated unit"),
    # over 300: 1250.50, 300.25, 1000.00
    (dict(operation="count", filters=[f("Amount (GBP)", "300", "gt")]), "3", None),
    (dict(operation="sum", column="Units", filters=[f("Region", "North", "ne"), f("Status", "open")]),
     "9", "no stated unit"),
    # (10 + 5 + 0 + 2.5 + 0) / 5
    (dict(operation="average", column="Discount"), "3.5", "%"),
])
def test_calculations_are_exact(orders, plan, expected, unit):
    lib, versions = orders
    result = _run(lib, versions, "orders.csv", **plan)
    assert (result.value, result.unit, result.verification) == (expected, unit, "verified")


def test_average_that_does_not_terminate_keeps_precision_and_says_it_rounded(lib):
    _csv(lib, "thirds.csv", [["Item", "Cost"], ["a", "1.00"], ["b", "1.00"], ["c", "2.00"]])
    versions = lib.ingest()
    result = _run(lib, versions, "thirds.csv", operation="average", column="Cost")
    assert result.value.startswith("1.33333333333333333333") and result.rounded == "1.33"
    assert "1.33 (rounded)" in render(result)


def test_decimal_arithmetic_has_no_binary_float_error(lib):
    _csv(lib, "cents.csv", [["Item", "Cost"]] + [[f"i{n}", "0.10"] for n in range(30)])
    versions = lib.ingest()
    assert _run(lib, versions, "cents.csv", operation="sum", column="Cost").value == "3.00"


def test_lookup_filter_difference_and_compare(orders):
    lib, versions = orders
    found = _run(lib, versions, "orders.csv", operation="lookup", filters=[f("Order", "O-1003")],
                 columns=["Units", "Amount (GBP)"])
    assert [o.original for o in found.operands] == ["0", "99.99"]  # zero is a value

    listed = _run(lib, versions, "orders.csv", operation="filter", filters=[f("Region", "South")],
                  columns=["Order", "Amount (GBP)"])
    assert [o.original for o in listed.operands] == ["O-1003", "99.99", "O-1004", "(45.00)"]

    def amount(order):
        return side("Order", order, "Amount (GBP)")

    gap = _run(lib, versions, "orders.csv", operation="difference", left=amount("O-1001"), right=amount("O-1002"))
    assert (gap.value, gap.unit) == ("950.25", "GBP")
    smaller = _run(lib, versions, "orders.csv", operation="compare", left=amount("O-1004"), right=amount("O-1003"))
    assert (smaller.relation, smaller.value) == ("less", "-144.99")
    assert "less than the second, by 144.99 GBP" in render(smaller)


def test_operands_citations_and_record(orders):
    lib, versions = orders
    result = _run(lib, versions, "orders.csv", operation="sum", column="Amount (GBP)",
                  filters=[f("Region", "North")])
    assert [(o.original, o.number, o.locator["record"], o.locator["column"]) for o in result.operands] == [
        ("1,250.50", "1250.50", 2, 5), ("300.25", "300.25", 3, 5)]
    cited = {e.chunk_id: e for e in result.evidence}
    for operand in result.operands:
        texts = {cited[c].text for c in operand.chunk_ids}
        assert any(operand.original in t and "North" in t for t in texts)  # the value and why it counts
    assert any(e.text.startswith("Columns: ") and "Amount (GBP)" in e.text for e in result.evidence)  # headings
    assert result.evidence_complete
    record = json.loads(json.dumps(result.to_record()))
    assert record["result"] == "1550.75" and record["unit"] == "GBP"
    assert record["filters"] == [f("Region", "North")] and record["plan"]["operation"] == "sum"
    assert [o["original"] for o in record["operands"]] == ["1,250.50", "300.25"]
    assert record["table"]["evidence_version_id"] in versions and record["table"]["content_hash"]
    answer = render(result)
    assert "Sum of Amount (GBP) over 2 rows where Region is North: 1,550.75 GBP" in answer
    assert all(e.citation_label in answer for e in result.evidence)


def test_maximum_names_and_cites_the_row_holding_it(orders):
    lib, versions = orders
    result = _run(lib, versions, "orders.csv", operation="max", column="Amount (GBP)")
    assert "for Order O-1001" in render(result)
    assert any("Order: O-1001;" in e.text for e in result.evidence)


# -- refusals ----------------------------------------------------------------------


@pytest.mark.parametrize(("rows", "plan", "code"), [
    ([["Item", "Qty"], ["a", "1"], ["b", ""]], dict(operation="sum", column="Qty"), "missing_values"),
    ([["Item", "Qty"], ["a", "1"], ["b", "n/a"]], dict(operation="min", column="Qty"), "missing_values"),
    ([["Item", "Qty"], ["a", "1"], ["b", "12a"]], dict(operation="sum", column="Qty"), "malformed_values"),
    ([["Item", "Qty"], ["a", "1"], ["b", "about 3"]], dict(operation="max", column="Qty"), "malformed_values"),
    ([["Item", "Cost"], ["a", "£10"], ["b", "$5"]], dict(operation="sum", column="Cost"), "incompatible_units"),
    ([["Item", "Cost"], ["a", "£10"], ["b", "5"]], dict(operation="sum", column="Cost"), "incompatible_units"),
    ([["Item", "Cost (GBP)"], ["a", "$10"], ["b", "5"]], dict(operation="sum", column="Cost (GBP)"),
     "incompatible_units"),
    ([["Item", "Cost", "Currency"], ["a", "10", "GBP"], ["b", "5", "USD"]], dict(operation="sum", column="Cost"),
     "incompatible_units"),
    ([["Item", "Cost", "Currency"], ["a", "10", "GBP"], ["b", "5", ""]], dict(operation="sum", column="Cost"),
     "incompatible_units"),
    ([["Item", "Weight", "Unit"], ["a", "10", "kg"], ["b", "5", "lb"]], dict(operation="sum", column="Weight"),
     "incompatible_units"),
    ([["Item", "Share"], ["a", "10%"], ["b", "5%"]], dict(operation="sum", column="Share"), "incompatible_units"),
    ([["Item", "Amount", "Amount"], ["a", "1", "2"]], dict(operation="sum", column="Amount"), "ambiguous_column"),
    ([["Item", "Qty"], ["a", "1"], ["b", "2"], ["Total", "3"]], dict(operation="sum", column="Qty"),
     "summary_rows"),
    ([["Item", "Qty"], ["a", "1"], ["Grand total", "1"]], dict(operation="count"), "summary_rows"),
    ([["Item", "Qty"], ["a", "1"], ["a", "2"]],
     dict(operation="lookup", filters=[f("Item", "a")], columns=["Qty"]), "ambiguous_row"),
    ([["Item", "Qty"], ["a", "1"]],
     dict(operation="lookup", filters=[f("Item", "z")], columns=["Qty"]), "no_matching_row"),
    ([["Item", "Qty"], ["a", "1"]], dict(operation="sum", column="Price"), "unknown_column"),
    ([["Item", "Region", "Qty"], ["a", "N", "1"], ["b", "", "2"]],
     dict(operation="sum", column="Qty", filters=[f("Region", "N")]), "missing_values"),
    ([["Item", "Qty"], ["a", "1"], ["b", "2", "3"]], dict(operation="sum", column="Qty"), "incomplete_data"),
    ([["Item", "Qty"], ["a", "1"], ["", ""], ["b", "2"]], dict(operation="sum", column="Qty"), "incomplete_data"),
    ([["Item", "Qty"], ["a", "1"], ["b", "007"]], dict(operation="sum", column="Qty"), "malformed_values"),
    ([["Item", "When"], ["a", "2026-01-01"], ["b", "03/04/2026"]],
     dict(operation="count", filters=[f("When", "2026-02-01", "lt")]), "malformed_values"),
    ([["Item", "Cost (GBP)"], ["a", "10"]],
     dict(operation="count", filters=[f("Cost (GBP)", "$5", "gt")]), "incompatible_units"),
])
def test_unreliable_requests_are_refused(lib, rows, plan, code):
    _csv(lib, "t.csv", rows)
    versions = lib.ingest()
    assert _refused(lib, versions, "t.csv", **plan).code == code


def test_semicolon_file_with_ambiguous_separators_is_refused(lib):
    _csv(lib, "de.csv", [["Teil", "Preis"], ["a", "1,250"], ["b", "2,000"]], delimiter=";")
    versions = lib.ingest()
    assert _refused(lib, versions, "de.csv", operation="sum", column="Preis").code == "malformed_values"


def test_missing_is_not_zero(lib):
    _csv(lib, "m.csv", [["Item", "Qty"], ["a", "4"], ["b", ""], ["c", "0"]])
    versions = lib.ingest()
    empty = _run(lib, versions, "m.csv", operation="lookup", filters=[f("Item", "b")], columns=["Qty"])
    assert empty.operands[0].original in (None, "") and "empty (no value; not zero)" in render(empty)
    counted = _run(lib, versions, "m.csv", operation="count", column="Qty")
    assert counted.value == "2" and "1 of 3 matching rows have no value" in counted.notes[0]


def test_a_total_row_can_be_filtered_out_and_a_currency_chosen(lib):
    _csv(lib, "t.csv", [["Item", "Cost", "Currency"], ["a", "10", "GBP"], ["b", "5", "USD"],
                        ["c", "2", "GBP"], ["Total", "99", "GBP"]])
    versions = lib.ingest()
    result = _run(lib, versions, "t.csv", operation="sum", column="Cost",
                  filters=[f("Currency", "GBP"), f("Item", "Total", "ne")])
    assert (result.value, result.unit) == ("12", "GBP")


def test_difference_between_incompatible_columns_is_refused(lib):
    _csv(lib, "t.csv", [["Item", "Net (GBP)", "Gross (USD)", "Weight (kg)"], ["a", "10", "12", "3"]])
    versions = lib.ingest()
    for other in ("Gross (USD)", "Weight (kg)"):
        refusal = _refused(lib, versions, "t.csv", operation="difference", left=side("Item", "a", other),
                           right=side("Item", "a", "Net (GBP)"))
        assert refusal.code == "incompatible_units"


def test_only_authorised_current_versions_are_computed(orders):
    lib, versions = orders
    table = _table(lib, versions, "orders.csv")
    plan = {"table": table, "operation": "count"}
    for scope in ([], ["ev_other"]):
        with pytest.raises(Refusal) as caught:
            lib.engine.execute(plan, scope)
        assert caught.value.code == "unknown_table"

    _csv(lib, "orders.csv", ORDERS[:3])
    newer = [v for v in lib.ingest() if v not in versions]
    with pytest.raises(Refusal):  # the old version is superseded
        lib.engine.execute(plan, versions)
    assert _run(lib, newer, "orders.csv", operation="count").value == "2"

    newest = _table(lib, newer, "orders.csv")
    lib.source_manager.deactivate_source(lib.source.id)
    with pytest.raises(Refusal):
        lib.engine.execute({"table": newest, "operation": "count"}, newer)
    lib.source_manager.request_hard_delete(lib.source.id)
    SourcePurgeService(lib.session_factory, lib.store).purge_source(lib.source.id)
    assert lib.engine.records(newer) == {}


@pytest.mark.parametrize("plan", [
    "not json",
    "[]",
    {"table": "t", "operation": "median", "column": "x"},
    {"table": "t", "operation": "sum"},
    {"table": "t", "operation": "sum", "column": "x", "sql": "DROP TABLE chunks"},
    {"table": "t", "operation": "sum", "column": "x", "values": ["1", "2"]},
    {"table": "t", "operation": "sum", "column": ["x", "y"]},
    {"table": "t", "operation": "lookup", "columns": ["x"], "filters": []},
    {"table": "t", "operation": "lookup", "columns": [], "filters": [f("a", "b")]},
    {"table": "t", "operation": "count", "filters": [{"column": "a", "value": 5}]},
    {"table": "t", "operation": "count", "filters": [{"column": "a", "op": "like", "value": "%"}]},
    {"table": "t", "operation": "count", "filters": [{"column": "a", "value": "b", "python": "x"}]},
    {"table": "t", "operation": "count", "filters": [f("a", "b")] * 7},
    {"table": "t", "operation": "difference", "left": {"column": "x", "filters": [f("a", "b")]}},
    {"operation": "count"},
])
def test_invalid_plans_are_rejected(plan):
    with pytest.raises(Refusal) as caught:
        parse_plan(plan)
    assert caught.value.code == "invalid_plan"


def test_code_in_a_plan_is_only_ever_a_name_or_value(orders):
    lib, versions = orders
    hostile = "__import__('os').system('true')"
    assert _refused(lib, versions, "orders.csv", operation="sum", column=hostile).code == "unknown_column"
    assert _refused(lib, versions, "orders.csv", operation="count",
                    filters=[f("Region", "x' OR '1'='1")]).code == "no_matching_row"


# -- spreadsheets ---------------------------------------------------------------------


def _book(lib, build) -> list[str]:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Stock"
    sheet.append(["Item", "Bin", "Qty", "Cost", "Weight (kg)"])
    for row in (["bolt", "A1", 10, 2.5, 0.2], ["nut", "A2", 40, 0.1, 0.05], ["gear", "B1", 3, 19.99, 1.5]):
        sheet.append(row)
    for n in (2, 3, 4):
        sheet.cell(n, 4).number_format = '"€"#,##0.00'
    build(book, sheet)
    book.save(lib.folder / "stock.xlsx")
    return lib.ingest()


def test_workbook_values_units_and_locators(lib):
    versions = _book(lib, lambda book, sheet: None)
    result = _run(lib, versions, "stock.xlsx", "Stock", operation="sum", column="Cost")
    assert (result.value, result.unit) == ("22.59", "EUR")  # 2.5 + 0.1 + 19.99
    assert [o.locator["cell"] for o in result.operands] == ["D2", "D3", "D4"]
    assert [e.location for e in result.evidence] == [
        f"Location: stock.xlsx > Stock, range A{n}:E{n}" for n in (2, 3, 4)]
    assert _run(lib, versions, "stock.xlsx", "Stock", operation="sum", column="Qty").value == "53"
    heavy = _run(lib, versions, "stock.xlsx", "Stock", operation="max", column="Weight (kg)")
    assert (heavy.value, heavy.unit) == ("1.5", "kg") and "for Item gear" in render(heavy)
    assert _refused(
        lib, versions, "stock.xlsx", "Stock", operation="difference", left=side("Item", "bolt", "Cost"),
        right=side("Item", "bolt", "Weight (kg)")).code == "incompatible_units"


def _dollars(book, sheet):
    sheet["D3"].number_format = '[$$-409]#,##0.00'


def _hidden(book, sheet):
    sheet.row_dimensions[3].hidden = True


def _filtered(book, sheet):
    sheet.auto_filter.ref = "A1:E4"
    sheet.auto_filter.add_filter_column(1, ["A1"])


def _gap(book, sheet):
    sheet.append([])
    sheet.append(["washer", "B2", 7, 0.02, 0.01])


def _merged(book, sheet):
    sheet.merge_cells("B2:B3")


def _no_cache(book, sheet):
    sheet["C4"] = "=C2+C3"


def _text(book, sheet):
    sheet["C3"] = "forty"


def _total(book, sheet):
    sheet.append(["Total", "", 53, 22.59, None])


@pytest.mark.parametrize(("build", "plan", "code"), [
    (_dollars, dict(operation="sum", column="Cost"), "incompatible_units"),
    (_hidden, dict(operation="sum", column="Qty"), "incomplete_data"),
    (_filtered, dict(operation="sum", column="Qty"), "incomplete_data"),
    (_gap, dict(operation="sum", column="Qty"), "incomplete_data"),
    (_merged, dict(operation="sum", column="Qty", filters=[f("Bin", "A1")]), "missing_values"),
    (_no_cache, dict(operation="sum", column="Qty"), "malformed_values"),
    (_text, dict(operation="sum", column="Qty"), "malformed_values"),
    (_total, dict(operation="sum", column="Qty"), "summary_rows"),
])
def test_unreliable_workbooks_are_refused(lib, build, plan, code):
    versions = _book(lib, build)
    assert _refused(lib, versions, "stock.xlsx", "Stock", **plan).code == code


def test_a_hidden_row_does_not_block_a_selection_that_excludes_it(lib):
    versions = _book(lib, _hidden)
    result = _run(lib, versions, "stock.xlsx", "Stock", operation="sum", column="Qty",
                  filters=[f("Item", "nut", "ne")])
    assert result.value == "13"


# -- an aggregate across the columns of one row ------------------------------------------------------------------------

MONTHS = [
    ["Year", "Jan", "Feb", "Mar", "Total"],
    ["2022", "0.5", "0.9", "0.9", "2.3"],
    ["2023", "1.1", "1.4", "1.4", "3.9"],
]


@pytest.fixture()
def months(lib):
    _csv(lib, "months.csv", MONTHS)
    return lib, lib.ingest()


def test_row_sum_adds_the_listed_columns_of_one_row(months):
    lib, versions = months
    # 1.1 + 1.4 + 1.4 = 3.9
    got = _run(lib, versions, "months.csv", operation="row_sum", filters=[f("Year", "2023")], columns=["Jan", "Feb", "Mar"])
    assert got.value == "3.9" and [o.column for o in got.operands] == ["Jan", "Feb", "Mar"]
    assert "Sum across Jan, Feb, Mar where Year is 2023: 3.9" in render(got)


def test_row_max_names_every_tied_column(months):
    lib, versions = months
    got = _run(lib, versions, "months.csv", operation="row_max", filters=[f("Year", "2023")], columns=["Jan", "Feb", "Mar"])
    assert got.value == "1.4"
    assert {o.column for o in got.operands[:2]} == {"Feb", "Mar"}  # the tie is kept; Jan comes after
    assert "in Feb, Mar" in render(got) and "tied" in " ".join(got.notes)
    low = _run(lib, versions, "months.csv", operation="row_min", filters=[f("Year", "2022")], columns=["Jan", "Feb", "Mar"])
    assert low.value == "0.5" and [o.column for o in low.operands][0] == "Jan"


def test_row_aggregate_needs_one_row_and_two_distinct_columns(months):
    lib, versions = months
    with pytest.raises(Refusal):  # an 'in' filter selects several rows
        _run(lib, versions, "months.csv", operation="row_sum", filters=[{"column": "Year", "op": "in", "values": ["2022", "2023"]}],
             columns=["Jan", "Feb"])
    with pytest.raises(Refusal):
        parse_plan({"operation": "row_sum", "table": "t", "filters": [f("Year", "2023")], "columns": ["Jan"]})
    with pytest.raises(Refusal):
        parse_plan({"operation": "row_sum", "table": "t", "filters": [f("Year", "2023")], "columns": ["Jan", "jan"]})


def test_row_aggregate_refuses_an_empty_cell_instead_of_reading_zero(lib):
    _csv(lib, "gaps.csv", [["Year", "A", "B"], ["2023", "4", ""], ["2024", "5", "6"]])
    versions = lib.ingest()
    refusal = _refused(lib, versions, "gaps.csv", operation="row_sum", filters=[f("Year", "2023")], columns=["A", "B"])
    assert refusal.code == "missing_values"


def test_row_aggregate_does_not_mix_units_from_the_column_headings(lib):
    _csv(lib, "mixed.csv", [["Year", "Sales (USD)", "Cost (EUR)"], ["2023", "10", "20"]])
    versions = lib.ingest()
    refusal = _refused(lib, versions, "mixed.csv", operation="row_sum", filters=[f("Year", "2023")], columns=["Sales (USD)", "Cost (EUR)"])
    assert refusal.code == "incompatible_units"


def test_a_column_that_states_dollars_is_not_rescaled_by_the_sheets_thousands_note():
    from docket.intelligence.tables.units import heading_states_whole_units

    avg = {"id": "a", "name": "All returns / AGI / Average (dollars)", "header_path": ["All returns", "AGI", "Average (dollars)"]}
    amount = {"id": "b", "name": "All returns / AGI / Amount", "header_path": ["All returns", "AGI", "Amount"]}
    table = {"columns": [avg, amount]}
    assert heading_states_whole_units(" ".join(avg["header_path"]), table, avg)  # a sibling states no unit: this one is set apart
    assert not heading_states_whole_units(" ".join(amount["header_path"]), table, amount)
    alone = {"id": "c", "name": "Revenue (USD)", "header_path": ["Revenue (USD)"]}
    assert not heading_states_whole_units("Revenue (USD)", {"columns": [alone]}, alone)  # nothing sets it apart: the note stays
    dollars = {"id": "d", "name": "Amount ($)", "header_path": ["AGI", "Amount ($)"]}
    assert not heading_states_whole_units("AGI Amount ($)", {"columns": [dollars, {**amount, "header_path": ["AGI", "Count"]}]}, dollars)


def test_a_listing_of_two_amounts_says_nothing_was_calculated(orders):
    lib, versions = orders
    note = "nothing was calculated"
    two = _run(lib, versions, "orders.csv", operation="lookup", filters=[f("Order", "O-1001")], columns=["Units", "Amount (GBP)"])
    assert note in render(two)
    one = _run(lib, versions, "orders.csv", operation="lookup", filters=[f("Order", "O-1001")], columns=["Amount (GBP)"])
    words = _run(lib, versions, "orders.csv", operation="lookup", filters=[f("Order", "O-1001")], columns=["Order", "Region"])
    assert note not in render(one) and note not in render(words)
