"""Source-backed filter-value bindings: each rule accepts what the table states, and invented/unrelated values stay refused."""

from __future__ import annotations

from docket.intelligence.tables.bindings import justify
from docket.intelligence.tables.question import _year_conflict, _year_established  # noqa: F401


def _table(labels, extra_cols=(), contexts=None, label_col="Item"):
    cols = [{"id": "c0", "name": label_col}] + [{"id": f"c{i + 1}", "name": n} for i, n in enumerate(extra_cols)]
    rows = []
    for i, label in enumerate(labels):
        row = {"id": f"r{i}", "cells": [{"column_id": "c0", "text": label, "value": label}]}
        if contexts and contexts.get(label):
            row["context"] = {"path": contexts[label]}
        rows.append(row)
    return {"columns": cols, "rows": rows}


def test_alias_binds_us_to_united_states():
    t = _table(["United States", "Canada"])
    b = justify("United States", "Item", "What was the figure for the US?", t)
    assert b and b.rule == "alias"


def test_alias_does_not_bind_an_unrelated_entity():
    t = _table(["United States", "Canada"])
    assert justify("Canada", "Item", "What was the figure for the US?", t) is None


def test_footnote_marker_binds_when_bare_label_is_unique():
    t = _table(["Manufacturing 1", "Mining"])
    b = justify("Manufacturing 1", "Item", "What was manufacturing in October?", t)
    assert b and b.rule == "footnote_marker"


def test_footnote_marker_refused_when_bare_label_also_stored():
    t = _table(["Manufacturing 1", "Manufacturing"])
    assert justify("Manufacturing 1", "Item", "What was manufacturing in October?", t) is None


def test_invented_value_is_never_bound():
    t = _table(["Mining", "Utilities"])
    assert justify("Manufacturing 1", "Item", "What was manufacturing?", t) is None


def test_content_words_any_order():
    t = _table(["Receipts, total government"])
    b = justify("Receipts, total government", "Item", "total receipts of the government", t)
    assert b and b.rule == "content_words"


def test_content_words_requires_every_word():
    t = _table(["Durable goods orders"])
    assert justify("Durable goods orders", "Item", "orders for something", t) is None


def test_aggregate_row_needs_a_total_cue():
    t = _table(["Total Goods Exports"])
    assert justify("Total Goods Exports", "Item", "What were goods exports in 2020?", t) is None
    assert justify("Total Goods Exports", "Item", "What were total exports of goods in 2020?", t) is not None


def test_year_month_keys_need_all_twelve_months_and_the_year_stated():
    t = _table(["x"], label_col="Month")
    t["rows"] = [{"id": f"r{m}", "cells": [{"column_id": "c0", "text": f"2020{m:02d}", "value": f"2020{m:02d}"}]} for m in range(1, 13)]
    every = [f"2020{m:02d}" for m in range(1, 13)]
    ok = justify(every[0], "Month", "total for 2020", t, op="in", siblings=tuple(every[1:]))
    assert ok and ok.rule == "year_month_keys"
    assert justify(every[0], "Month", "total for 2021", t, op="in", siblings=tuple(every[1:])) is None
    assert justify(every[0], "Month", "total for 2020", t, op="in", siblings=tuple(every[1:6])) is None


def test_section_member_via_heading_named_in_question():
    t = _table(["Education"], contexts={"Education": ["Education services:"]})
    t["rows"].append({"id": "x", "cells": [{"column_id": "c0", "text": "Health", "value": "Health"}], "context": {"path": ["Health services:"]}})
    b = justify("Education", "Item", "How many education services employees?", t)
    assert b is not None


def test_parenthetical_qualifiers_are_ignored_when_label_is_named():
    label = "Unmarried Individuals (other than Surviving Spouses and Heads of Households) (§ 1(j)(2)(C))"
    t = _table([label, "Married Filing Jointly (§ 1(j)(2)(A))"])
    b = justify(label, "Item", "standard deduction for unmarried individuals", t)
    assert b and b.rule == "label_qualifier"
    assert justify(label, "Item", "standard deduction for a corporation", t) is None


def test_year_established_by_document_but_not_against_a_conflicting_row():
    assert _year_established("2024", "", "", "fy2024 budget", "", "")
    assert not _year_established("2024", "", "", "", "", "")
    assert _year_conflict("2024", "", "", "2023 feb-dec") == "2023"
    assert _year_conflict("2024", "", "", "2024 feb-dec") == ""


def test_footnote_marker_when_the_bare_label_row_holds_no_figure_in_the_needed_columns():
    t = _table(["Manufacturing 1", "Manufacturing"], extra_cols=("Oct", "Average"))
    for row, vals in zip(t["rows"], ([("c1", "76.0"), ("c2", "78.2")], [("c1", "75.0")])):
        row["cells"] += [{"column_id": c, "text": v, "value": v} for c, v in vals]
    q = "What was manufacturing in October compared with its average?"
    assert justify("Manufacturing 1", "Item", q, t) is None  # no columns given: the other row could be meant
    assert justify("Manufacturing 1", "Item", q, t, needed=("Oct",)) is None  # the bare row has an October figure
    assert justify("Manufacturing 1", "Item", q, t, needed=("Oct", "Average")).rule == "footnote_marker"


def test_period_section_path_binds_the_period_the_question_states():
    t = _table(["September", "September"], contexts=None, label_col="Period")
    t["rows"][0]["context"] = {"path": ["FY 2023"]}
    t["rows"][1]["context"] = {"path": ["FY 2024"]}
    assert justify("FY 2024 / September", "Period", "receipts in September of fiscal year 2024", t).rule in ("unqualified_block", "section_member")
    assert justify("FY 2025 / September", "Period", "receipts in September of fiscal year 2025", t) is None


def test_year_span_written_two_ways_binds_only_the_same_consecutive_years():
    t = _table(["21-22", "22-23"], label_col="Year")
    assert justify("21-22", "Year", "degrees awarded in 2021-22", t).rule == "year_span_form"
    assert justify("21-22", "Year", "degrees awarded in 2021-2022", t).rule == "year_span_form"
    assert justify("21-22", "Year", "degrees awarded in 2022-23", t) is None
    assert justify("21-22", "Year", "degrees awarded in 2021", t) is None


def test_a_path_value_binds_when_a_line_number_column_precedes_the_label_column():
    from docket.intelligence.tables.engine import _first_text_column
    cols = [{"id": "n", "name": "Line", "index": 0}, {"id": "l", "name": "Description", "index": 1}]
    rows = [{"id": "r", "cells": [{"column_id": "n", "value": 4, "value_type": "number"}, {"column_id": "l", "value": "Education", "value_type": "text"}]}]
    table = {"columns": cols, "rows": rows}
    assert _first_text_column(table, cols[1]) and not _first_text_column(table, cols[0])


def test_a_heading_tail_is_covered_by_the_question_not_the_whole_path_above_it():
    t = _table(["Education", "Education"], contexts=None)
    t["rows"][0]["context"] = {"path": ["Direct expenditure by function", "Education services:"]}
    t["rows"][1]["context"] = {"path": ["General revenue", "Current charges"]}
    q = "total state and local education spending"
    assert justify("Education services: / Education", "Item", q, t).rule == "unqualified_block"
