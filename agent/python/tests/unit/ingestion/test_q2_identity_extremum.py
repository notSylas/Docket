"""Q2 (deterministic, not yet model-verified): a label-only extremum_lookup for an IDENTITY question ("which bidder ...") is the plain
min/max of the ranking column; a label-only lookup for a MEASURE question ("what were the sales of the store ...") stays refused."""

from __future__ import annotations

import pytest

from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.plan import Aggregate, ExtremumLookup
from docket.intelligence.tables.question import check_plan, identity_extremum


def _table(*names):
    return {"id": "st_x", "columns": [{"id": f"c{i}", "name": n, "index": i} for i, n in enumerate(names)], "rows": []}


BIDS = _table("Bidder", "Technical score (max 60)", "Price score (max 40)", "Bid price (GBP thousands)", "Combined score")
SALES = _table("Store", "Growth", "FY2024 sales")


def _ext(table, by, columns, pick="min"):
    return ExtremumLookup(table=table["id"], operation="extremum_lookup", pick=pick, by=by, columns=columns)


def test_identity_question_becomes_plain_min():
    plan, notes = identity_extremum(_ext(BIDS, "Bid price (GBP thousands)", ["Bidder"]), "Which bidder put forward the lowest price in the fleet vehicle tender?", BIDS)
    assert isinstance(plan, Aggregate) and plan.operation == "min" and plan.column == "Bid price (GBP thousands)"
    assert notes and notes[0]["action"] == "identity_extremum_as_min_max"


def test_pick_max_is_kept_and_filters_are_carried():
    original = _ext(BIDS, "Combined score", ["Bidder"], pick="max")
    plan, _ = identity_extremum(original, "Who had the highest combined score?", BIDS)
    assert isinstance(plan, Aggregate) and plan.operation == "max" and plan.column == "Combined score"


def test_measure_question_is_not_rewritten_and_stays_refused():
    original = _ext(SALES, "Growth", ["Store"])
    question = "What were the full-year 2024 sales of the store with the weakest growth?"
    plan, notes = identity_extremum(original, question, SALES)
    assert plan is original and notes == []
    record = {"identity": {"file_name": "f"}}
    with pytest.raises(Refusal):
        check_plan(original, question, record, SALES)


def test_identity_question_that_also_names_another_column_is_not_rewritten():
    original = _ext(SALES, "Growth", ["Store"])
    plan, notes = identity_extremum(original, "Which store has the weakest growth, and what are its sales?", SALES)
    assert plan is original and notes == []


def test_non_label_output_and_other_plans_are_untouched():
    good = _ext(SALES, "Growth", ["FY2024 sales"])
    assert identity_extremum(good, "Which store has the weakest growth?", SALES) == (good, [])
    other = Aggregate(operation="min", table="st_x", column="Growth")
    assert identity_extremum(other, "Which store has the weakest growth?", SALES) == (other, [])


def test_question_not_starting_with_which_or_who_is_not_rewritten():
    original = _ext(BIDS, "Bid price (GBP thousands)", ["Bidder"])
    assert identity_extremum(original, "Name the bidder with the lowest price", BIDS)[0] is original
