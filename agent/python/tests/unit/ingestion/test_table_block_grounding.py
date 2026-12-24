"""Structural grounding of row labels: stored accounting prefixes ("Equals: Personal saving"), block headings as
parents of a row, a printed caption as the home of "percent change", and the planner's schema listing. Hand-built
tables; no ingestion, no model."""

from __future__ import annotations

import copy

import pytest

from docket.documents.parsing.table_sections import apply_sections
from docket.documents.structure.build import assemble
from docket.intelligence.tables.engine import _Context, _matching
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.plan import Filter, parse_plan
from docket.intelligence.tables.query import describe
from docket.intelligence.tables.question import check_plan

ANNUAL = "Billions of chained (2017) dollars, seasonally adjusted at annual rates"
LEVEL = "Change from preceding period in billions of chained (2017) dollars, seasonally adjusted at annual rates"
PERCENT = "Percent change from preceding period in chained (2017) dollars, seasonally adjusted at monthly rates"
D22 = ("In Table 4 of the June 2024 release, what was the percent change from the preceding period in chained "
       "(2017) dollars for durable goods in May 2024?")


def _cell(column, value):
    return {"column": column, "value": value, "value_type": "text", "locator": {}}


def _row(n, label, *values):
    return {"locator": {"parser_row": n}, "cells": [_cell(0, label)] + [_cell(i, v) for i, v in enumerate(values, 1)]}


def _stored(table):
    apply_sections(table)
    stored = assemble(
        {"evidence_version_id": "v1"}, "document", {"blocks": [], "sections": [], "tables": [copy.deepcopy(table)]}
    )["tables"][0]
    for row in stored["rows"]:
        row.update(coverage=1.0, passages=["chk"])
    return stored


def _columns(*names):
    return [{"index": 0, "name": "Column 1", "header_path": []},
            *({"index": i, "name": n, "header_path": n.split(" / ")} for i, n in enumerate(names, 1))]


def table4():
    return _stored({"columns": _columns("2024 / April", "2024 / May"), "header_basis": "parser_column_header", "rows": [
        _row(1, f"{ANNUAL}:"), _row(2, "Goods", "5,417.8", "5,465.1"), _row(3, "Durable goods", "2,041.2", "2,087.4"),
        _row(4, f"{LEVEL}:"), _row(5, "Goods", "-24.4", "47.3"), _row(6, "Durable goods", "-10.6", "46.1"),
        _row(7, f"{PERCENT}:"), _row(8, "Goods", "-0.4", "0.9"), _row(9, "Durable goods", "-0.5", "2.3"),
    ]})


def table1():
    return _stored({"columns": _columns("2024 / Jan.", "2024 / Feb."), "header_basis": "parser_column_header", "rows": [
        _row(1, "Personal income", "23,560.0", "23,626.3"), _row(2, "Less: Personal outlays", "19,000.0", "19,100.0"),
        _row(3, "Equals: Personal saving", "830.1", "790.0"), _row(4, "Plus: Interest", "5.0", "6.0"),
        _row(5, "Less: Interest", "1.0", "2.0"),
    ]})


RECORD = {"identity": {"file_name": "bea_june.pdf"}, "kind": "document"}


def lookup(value, column="2024 / May", label="Column 1"):
    return parse_plan({"operation": "lookup", "table": "T", "columns": [column],
                       "filters": [{"column": label, "op": "eq", "value": value}]})


def check(question, plan, table, **kw):
    check_plan(plan, question, RECORD, table, **kw)


def refused(question, plan, table, code="plan_mismatch", **kw):
    with pytest.raises(Refusal) as caught:
        check(question, plan, table, **kw)
    assert caught.value.code == code, caught.value.message


def one_row(table, value, column="2024 / May"):
    """The row the engine's own matcher selects for the value, or its refusal."""
    ctx = _Context("v1", {"kind": "workbook", "identity": {"file_name": "t.xlsx"}}, table, {})
    found = _matching(ctx, [Filter(column="Column 1", op="eq", value=value)], every_row_must_be_decided=False)
    if not found:
        raise Refusal("no_matching_row", "no row")
    if len(found) > 1:
        raise Refusal("ambiguous_row", "several rows")
    return found[0]


def cell(row, table, column="2024 / May"):
    wanted = next(c["id"] for c in table["columns"] if c["name"] == column)
    return next(c["value"] for c in row["cells"] if c["column_id"] == wanted)


# -- a block heading the question only partly repeats ----------------------------------------------------------


def test_a_block_heading_the_question_partly_repeats_grounds_the_one_row_it_singles_out():
    table = table4()
    check(D22, lookup(f"{PERCENT} / Durable goods"), table)
    row = one_row(table, f"{PERCENT}: / Durable goods")
    assert cell(row, table) == "2.3"


def test_the_percent_change_block_heading_is_a_stored_measure_not_a_calculation():
    table = table4()
    check(D22, lookup(f"{PERCENT} / Durable goods"), table)  # the phrase is in the row's block heading
    # the same question computed, or about a row whose block does not carry the phrase, stays unsupported
    refused("Calculate the percent change for durable goods in May 2024 in Table 4 in chained (2017) dollars",
            lookup(f"{PERCENT} / Durable goods"), table, "unsupported")
    refused("What was the percent change for durable goods in chained (2017) dollars in May 2024?",
            lookup(f"{ANNUAL} / Durable goods"), table, "unsupported")


def test_another_block_of_the_same_label_is_not_silently_substituted():
    table = table4()
    # the question asks for the percent change block; the annual-rates and level blocks are not accepted for it
    refused(D22, lookup(f"{ANNUAL} / Durable goods"), table, "unsupported")  # no stored "percent change" there
    refused(D22, lookup(f"{LEVEL} / Durable goods"), table, "unsupported")
    # without the measure words in the question the tie between the three blocks is not broken either
    refused("In Table 4, what was durable goods in chained (2017) dollars in May 2024?",
            lookup(f"{LEVEL} / Durable goods"), table)


def test_a_block_that_is_not_in_the_table_is_an_invented_filter():
    table = table4()
    refused(D22, lookup("Chained (2017) dollars: / Durable goods"), table, "unsupported")
    refused(D22, lookup(f"{PERCENT} / Services"), table, "unsupported")  # the label is not in the question or the table
    refused("In Table 4, what was durable goods in May 2024?", lookup("Chained (2017) dollars: / Durable goods"), table)


def test_a_label_alone_that_several_blocks_carry_is_ambiguous_for_the_engine():
    table = table4()
    with pytest.raises(Refusal) as caught:
        one_row(table, "Durable goods")
    assert caught.value.code == "ambiguous_row"


def test_a_question_that_names_no_block_cannot_pick_one():
    table = table4()
    question = "In Table 4, what was durable goods in May 2024?"
    refused(question, lookup(f"{PERCENT} / Durable goods"), table)


def test_the_period_and_numeric_constraints_still_apply_to_a_block_plan():
    table = table4()
    refused(D22.replace("May 2024", "May 2023"), lookup(f"{PERCENT} / Durable goods", "2024 / May"), table)
    refused(D22 + " It must be more than 2.5.", lookup(f"{PERCENT} / Durable goods"), table)  # threshold dropped


def test_a_printed_caption_carries_a_stored_percent_change_measure():
    table = _stored({"columns": _columns("2024 / May"), "header_basis": "parser_column_header",
                     "rows": [_row(1, "Disposable personal income", "0.9"), _row(2, "Services", "2.9")]})
    question = ("In Table 6, what was the percent change from the month one year ago in real PCE for services "
                "in May 2024?")
    plan = lookup("Services")
    refused(question, plan, table, "unsupported")
    check(question, plan, table, context=("Table 6. Real Disposable Personal Income: Percent Change from Month One Year Ago",))
    refused("Calculate the " + question[len("In Table 6, what was the "):], plan, table, "unsupported",
            context=("Table 6. Percent Change from Month One Year Ago",))


# -- accounting prefixes -----------------------------------------------------------------------------------------


Q20 = "According to BEA's June 2024 release, what was personal saving in billions of dollars for January 2024?"


def test_a_stored_prefix_does_not_have_to_be_in_the_question_and_keeps_its_meaning():
    table = table1()
    plan = lookup("Equals: Personal saving", "2024 / Jan.")
    check(Q20, plan, table)
    assert cell(one_row(table, "Equals: Personal saving", "2024 / Jan."), table, "2024 / Jan.") == "830.1"
    assert cell(one_row(table, "Personal saving", "2024 / Jan."), table, "2024 / Jan.") == "830.1"
    # a different marker is a different row
    with pytest.raises(Refusal) as caught:
        one_row(table, "Less: Personal saving", "2024 / Jan.")
    assert caught.value.code == "no_matching_row"


def test_a_label_two_markers_share_is_ambiguous_when_written_without_one():
    table = table1()
    with pytest.raises(Refusal) as caught:
        one_row(table, "Interest", "2024 / Jan.")
    assert caught.value.code == "ambiguous_row"
    assert cell(one_row(table, "Plus: Interest", "2024 / Jan."), table, "2024 / Jan.") == "5.0"
    assert cell(one_row(table, "Less: Interest", "2024 / Jan."), table, "2024 / Jan.") == "1.0"


def test_a_prefixed_label_the_question_does_not_name_is_still_an_invented_filter():
    refused(Q20, lookup("Equals: Total income", "2024 / Jan."), table1())
    refused(Q20, lookup("Equals: Personal outlays", "2024 / Jan."), table1())


# -- what the planner is shown ------------------------------------------------------------------------------------


def test_the_planner_sees_full_column_names_and_every_section_row_label():
    long = "Generation at Utility Scale Facilities / Total Generation at Utility Scale Facilities"
    rows = [_row(1, "Annual Totals:")] + [_row(2 + i, str(2016 + i), str(i)) for i in range(10)]
    table = _stored({"columns": _columns(long, "Net Generation From Utility and Small Scale Facilities / Estimated Total Solar Photovoltaic"),
                     "header_basis": "parser_column_header", "rows": rows})
    text = describe("T1", {"identity": {"file_name": "eia.xlsx"}}, table)
    assert f'column "{long}"' in text and "…" not in text
    assert "Estimated Total Solar Photovoltaic" in text
    assert '"Annual Totals: / 2025"' in text or "Annual Totals / 2025" in text.replace(":", "")
