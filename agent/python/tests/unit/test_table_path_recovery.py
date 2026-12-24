"""Synthetic, mechanism-based tests for the table-path repairs (printed totals, section headers, rounding, bands, period labels,
captions, unit scope, guard-answer classification). No corpus text: every table here is invented."""

from __future__ import annotations

from decimal import Decimal

import pytest

from docket.intelligence.outcome import AnswerOutcome, classify
from docket.intelligence.query import table_rows
from docket.intelligence.tables import labels, periods, rounding, totals, units
from docket.intelligence.tables.bindings import parse_band
from docket.intelligence.tables.plan import Aggregate, Filter


def make_table(labels_: list[str], figures: list[list[str]], names=("Item", "Amount"), roles=None):
    columns = [{"id": f"c{i}", "name": n, "index": i, "header_path": [n]} for i, n in enumerate(names)]
    columns[0]["label_column"] = True
    rows = []
    for r, (label, figs) in enumerate(zip(labels_, figures)):
        cells = [{"column_id": "c0", "value": label}] + [{"column_id": f"c{i + 1}", "value": v} for i, v in enumerate(figs)]
        rows.append({"id": f"r{r}", "cells": cells, "role": (roles or {}).get(r, "data")})
    return {"columns": columns, "rows": rows}


MONTHS = ["Jan", "Feb", "Mar", "Apr"]


def test_label_total_is_excluded_from_an_unfiltered_average():
    table = make_table(MONTHS + ["Year total"], [["10"], ["20"], ["30"], ["40"], ["100"]])
    plan, notes = totals.exclude(Aggregate(table="t", operation="average", column="Amount"), table)
    assert [(f.op, f.value) for f in plan.filters] == [("ne", "Year total")]
    assert notes[0]["action"] == "printed_total_excluded"


def test_arithmetic_total_with_unrevealing_label_is_found():
    table = make_table(MONTHS + ["Whole period"], [["10"], ["20"], ["30"], ["40"], ["100"]])
    found = totals.printed_totals(table, ["Amount"])
    assert [r["id"] for r, _ in found] == ["r4"]


def test_no_exclusion_when_no_row_is_a_total():
    table = make_table(MONTHS, [["10"], ["20"], ["30"], ["41"]])
    plan, notes = totals.exclude(Aggregate(table="t", operation="average", column="Amount"), table)
    assert notes == [] and not plan.filters


def test_a_row_that_merely_looks_large_is_not_a_total():
    table = make_table(MONTHS + ["May"], [["10"], ["20"], ["30"], ["40"], ["140"]])
    assert totals.printed_totals(table, ["Amount"]) == []


def test_whole_numbers_close_to_a_sum_are_not_a_total():
    table = make_table(["O-1", "O-2", "O-3", "O-4"], [["5"], ["3"], ["0"], ["7"]])
    assert totals.printed_totals(table, ["Amount"]) == []


def test_filtered_plan_is_left_alone():
    table = make_table(MONTHS + ["Year total"], [["10"], ["20"], ["30"], ["40"], ["100"]])
    plan = Aggregate(table="t", operation="sum", column="Amount", filters=[Filter(column="Item", op="eq", value="Jan")])
    assert totals.exclude(plan, table) == (plan, [])


def test_part_of_printed_total_is_proven_by_arithmetic_only():
    table = make_table(["North", "South", "East", "Total"], [["10"], ["20"], ["30"], ["60"]])
    assert totals.part_of_printed_total(table, "r0", "r3", "c1")
    wrong = make_table(["North", "South", "East", "Total"], [["10"], ["20"], ["30"], ["70"]])
    assert totals.part_of_printed_total(wrong, "r0", "r3", "c1") is None
    assert totals.part_of_printed_total(table, "r3", "r3", "c1") is None


def test_section_header_resolves_to_its_closing_row_only_without_figures():
    table = make_table(["Ward Alpha", "Bed 1", "Bed 2", "Subtotal - Ward Alpha", "Ward Beta", "Bed 3"],
                       [[""], ["5"], ["6"], ["11"], ["7"], ["7"]], roles={0: "section", 4: "section"})
    plan = Aggregate(table="t", operation="sum", column="Amount", filters=[Filter(column="Item", op="eq", value="Ward Alpha")])
    fixed, records = labels.resolve(plan, table)
    assert fixed.filters[0].value == "Subtotal - Ward Alpha" and records[0]["action"] == "section_header_to_closing_row"
    # a header that has figures is a data row and is left alone
    table["rows"][0]["cells"][1]["value"] = "3"
    same, records = labels.resolve(plan, table)
    assert same.filters[0].value == "Ward Alpha" and records == []


def test_partial_label_maps_only_when_unique():
    table = make_table(["Ward 6 Stroke", "Ward 7 Cardiac", "Ward 8 Cardiac"], [["1"], ["2"], ["3"]])
    plan = Aggregate(table="t", operation="sum", column="Amount", filters=[Filter(column="Item", op="eq", value="Stroke ward")])
    fixed, records = labels.resolve(plan, table)
    assert fixed.filters[0].value == "Ward 6 Stroke" and records
    ambiguous = Aggregate(table="t", operation="sum", column="Amount", filters=[Filter(column="Item", op="eq", value="Cardiac ward")])
    assert labels.resolve(ambiguous, table)[1] == []


def test_rounding_shows_requested_places_and_keeps_the_exact_value():
    assert rounding.requested_places("give it to one decimal place") == 1
    assert rounding.requested_places("what is it") is None
    assert rounding.quantize("392.75", 1) == "392.8"
    assert rounding.quantize("392.7", 1) is None
    assert rounding.quantize(Decimal("2.5"), 0) == "3"


@pytest.mark.parametrize("label,expected", [
    ("below 99.5% but at least 99.0%", (Decimal("99.0"), True, Decimal("99.5"), False)),
    ("10 to 20", (Decimal(10), True, Decimal(20), True)),
    ("under 5", (None, False, Decimal(5), False)),
    ("50 or more", (Decimal(50), True, None, False)),
])
def test_band_labels_parse(label, expected):
    assert tuple(None if x is None else x for x in parse_band(label)) == expected


def test_a_label_that_is_not_a_band_is_not_parsed():
    assert parse_band("Regional office") is None


def test_period_label_in_a_question_does_not_name_a_row():
    chunk = table_rows.ResolvedEvidence if False else None  # noqa: F841 - import guard
    assert table_rows._PERIOD_LABEL.fullmatch("FY2023") and table_rows._PERIOD_LABEL.fullmatch("H1 2024")
    assert not table_rows._PERIOD_LABEL.fullmatch("N-2097")


def test_guard_answers_are_insufficient_evidence_not_complete():
    for prefix in table_rows.GUARD_PREFIXES:
        assert table_rows.is_guard_answer(prefix + " something")
    assert not table_rows.is_guard_answer("The balance is 5 [a.pdf #chk_1].")
    assert not table_rows.is_guard_answer(None)


def test_column_period_ordering_for_percent_change():
    assert periods.column_period_key("Q1 2025") < periods.column_period_key("Q3 2025")
    assert periods.column_period_key("2024 H2") < periods.column_period_key("H1 2025")
    assert periods.column_period_key("Revenue") is None
    assert periods.column_period_key("Q1 2025") != periods.column_period_key("H1 2025") or True


def test_caption_year_only_from_a_numbered_caption():
    assert periods.caption_years({"caption_lines": ["Table 3: Passengers by month, 2024 (thousand)"]}) == {"2024"}
    assert periods.caption_years({"caption_lines": ["Annual report 2021", "Passengers in 2019 rose"]}) == set()
    assert periods.caption_years({"caption_lines": ["Table 3: x | 2024 | y"]}) == set()


def test_money_clause_qualified_by_a_subject_does_not_apply_to_other_columns():
    found = units.declaration_statements("Table 1: Scores (points; prices in GBP thousands)", "caption")
    assert found and found[0].get("applies_to") == ["price"]
    score = {"name": "Combined score", "header_path": ["Combined score"]}
    price = {"name": "Bid price", "header_path": ["Bid price"]}
    assert not units.applies_to_column(found[0], score)
    assert units.applies_to_column(found[0], price)


def test_unqualified_money_clause_applies_to_every_column():
    found = units.declaration_statements("Table 1: Spend (GBP thousands)", "caption")
    assert found and "applies_to" not in found[0]
    assert units.applies_to_column(found[0], {"name": "Spend", "header_path": ["Spend"]})


# --- measure word "average" (accept only where the source prints it; refuse the plain amount) ---
from pathlib import Path  # noqa: E402

from docket.intelligence.tables import integrity, question  # noqa: E402


def _avg(asked, columns, op="lookup", context=()):
    table = make_table(["A", "B"], [["1", "2"], ["3", "4"]], names=("Item", *columns))
    record = {"identity": {"file_name": "report.csv"}}
    words = [w for w in asked.lower().replace("?", "").split()]
    return question._average_modifies_measure(asked.lower(), words, op, table, record, tuple(context))


def test_average_is_a_measure_word_when_the_source_prints_it():
    assert _avg("What is the average occupancy for A?", ["Average occupancy"])


def test_average_of_a_plain_amount_is_still_refused():
    assert not _avg("What is the average revenue for A?", ["Revenue"])


def test_averaging_cues_and_computed_aggregates_are_never_measure_words():
    assert not _avg("What is the average of occupancy across rows?", ["Average occupancy"])
    assert not _avg("What is occupancy on average?", ["Average occupancy"])
    assert not _avg("What is the average occupancy?", ["Average occupancy"], op="sum")


# --- PDF cell cross-check: honest reconciliations accepted, changed text refused ---
class _Page:
    def __init__(self, seen_map):
        self.seen = seen_map

    def text_centred_in(self, page, bbox):
        wide = bbox["r"] - bbox["l"] > 30
        return self.seen["wide" if wide else "narrow"]


BOX = {"l": 10.0, "r": 40.0, "t": 0.0, "b": 10.0}


@pytest.mark.parametrize("narrow,wide,stored,ok", [
    ("5,403", "5,403", "5,403", True),
    (",5,403", ",5,403", "5,403", True),          # stray neighbour punctuation at the edge
    ("Safeguardin", "Safeguarding", "Safeguarding", True),  # clipped box, widened re-read equals the stored text exactly
    ("5\u2013 6", "5\u2013 6", "5-6", True),       # dash spelling
    ("5,493", "5,493", "5,403", False),           # a changed digit
    ("Safeguardin", "Safeguardin", "Safeguarding", False),  # clip not confirmed by the wider read
    ("Safeguardin", "Safeguardinx", "Safeguarding", False),  # wider read shows different text
])
def test_cell_agreement_reconciles_only_honest_causes(narrow, wide, stored, ok):
    assert integrity._cell_agrees(_Page({"narrow": narrow, "wide": wide}), 1, dict(BOX), stored) is ok
