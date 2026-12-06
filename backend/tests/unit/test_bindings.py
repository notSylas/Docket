"""Source-backed filter-value bindings: each rule accepts what the table states, and invented/unrelated values stay refused."""

from __future__ import annotations

from docket.services.tables.bindings import justify
from docket.services.tables.question import _year_conflict, _year_established  # noqa: F401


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
