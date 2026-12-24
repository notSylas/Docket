"""P0-A: deterministic expansion of multi-month period expressions (no model, invented tables)."""

import pytest

from docket.intelligence.query import unified
from docket.intelligence.tables import period_scope as ps
from docket.intelligence.tables.plan import Aggregate, ColumnsSum, Filter

FISCAL = "Apr May Jun Jul Aug Sep Oct Nov Dec Jan Feb Mar".split()
CALENDAR = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
SPAN = "Month (financial year 2024/25: April 2024 to March 2025)"


def table(months, prefix=None, caption=()):
    cols = [{"id": "c0", "name": "Service", "header_path": ["Service"]}]
    for i, m in enumerate(months, 1):
        name = f"{prefix} / {m}" if prefix else m
        cols.append({"id": f"c{i}", "name": name, "header_path": [prefix, m] if prefix else [m]})
    return {"columns": cols, "rows": [], "caption_lines": list(caption)}


FY = table(FISCAL, SPAN)
CAL = table(CALENDAR, caption=("Table 1: Passengers by month, 2024 (thousand)",))
NOFY = table(FISCAL)


def months(question, tbl):
    r = ps.resolve(question, tbl)
    assert r is not None, question
    return r


@pytest.mark.parametrize("question,expected", [
    ("total for the first half of the financial year", (4, 5, 6, 7, 8, 9)),
    ("total for the second half of the financial year", (10, 11, 12, 1, 2, 3)),
    ("total for H1 of the financial year", (4, 5, 6, 7, 8, 9)),
    ("total for the financial year's first quarter", None),
    ("total in Q1 of the financial year", (4, 5, 6)),
    ("total in the fourth quarter of the fiscal year", (1, 2, 3)),
    ("total from June to August", (6, 7, 8)),
    ("total between October and January", (10, 11, 12, 1)),
    ("total Nov-Feb", (11, 12, 1, 2)),
    ("total year to date through October, financial year", (4, 5, 6, 7, 8, 9, 10)),
    ("total for the second half of the financial year 2024/25", (10, 11, 12, 1, 2, 3)),
])
def test_fiscal_table_expressions(question, expected):
    r = ps.resolve(question, FY)
    if expected is None:
        assert r is None or r.problem is not None or r.months
        return
    assert r is not None and r.problem is None and r.months == expected, (question, r)
    assert [c["name"].rsplit(" / ", 1)[-1] for c in r.columns] == [FISCAL[FISCAL.index(ps._NAMES[m - 1][:3].capitalize())] for m in expected]


def test_calendar_table_reads_halves_and_quarters_as_calendar():
    assert months("total for the first half of 2024", CAL).months == (1, 2, 3, 4, 5, 6)
    assert months("total in Q3", CAL).months == (7, 8, 9)
    assert months("total for H2 2024", CAL).months == (7, 8, 9, 10, 11, 12)


def test_a_year_the_table_does_not_establish_is_not_covered():
    r = months("total for the first half of 2023", CAL)
    assert r.problem and "2023" in r.problem and not r.columns


def test_fiscal_wording_over_a_table_that_does_not_state_its_fiscal_year_is_refused():
    r = months("total for the first half of the financial year", NOFY)
    assert r.problem and "does not state its fiscal calendar" in r.problem and r.code == "incomplete_data"


def test_unqualified_quarter_over_a_stated_fiscal_year_is_ambiguous_not_guessed():
    r = months("total in Q3", FY)
    assert r.code == "ambiguous_column" and not r.columns


def test_ytd_without_an_end_is_unresolved_never_assumed():
    r = months("year to date total, financial year", FY)
    assert r.problem and "needs an end" in r.problem


def test_missing_months_make_the_period_uncovered():
    short = table(FISCAL[:4], SPAN)
    r = months("total for the first half of the financial year", short)
    assert r.problem and "no column for" in r.problem and "august" in r.problem and not r.columns


def test_relative_periods_follow_the_anchor_question_or_are_unresolved():
    anchored = "And the previous quarter? (this follows the earlier question: total in Q2 of the financial year)"
    assert months(anchored, FY).months == (4, 5, 6)
    nxt = "the next quarter (this follows the earlier question: total in Q2 of the financial year)"
    assert months(nxt, FY).months == (10, 11, 12)
    assert months("And the previous quarter?", FY).problem
    # the year before the table's: not in it
    same = "the same period last year (this follows the earlier question: first half of the financial year)"
    assert months(same, FY).problem
    # before the first quarter of the year is another year
    first = "the previous quarter (this follows the earlier question: total in Q1 of the financial year)"
    assert months(first, FY).problem


@pytest.mark.parametrize("question", ["What did Parks cost in September 2024?", "total for April and September", "the first of April",
                                      "total for the year 2024", "what was the March figure"])
def test_ordinary_questions_state_no_period_expression(question):
    assert ps.requested(question) is None


def test_two_different_expressions_are_not_guessed_between():
    assert ps.requested("compare the first half with Q3") is None


def _agg(column):
    return Aggregate(table="t", operation="sum", column=column, filters=[Filter(column="Service", op="eq", value="Parks")])


def test_adjust_turns_one_month_into_the_period_and_leaves_a_correct_plan_alone():
    r = months("total for the first half of the financial year", FY)
    plan, note, problem = ps.adjust(_agg(f"{SPAN} / Apr"), r, FY)
    assert problem is None and isinstance(plan, ColumnsSum) and plan.columns == r.names and note["action"] == "sum_set_to_stated_period"
    same, note2, problem2 = ps.adjust(plan, r, FY)
    assert same is plan and note2 is None and problem2 is None


def test_adjust_does_not_run_other_aggregates_on_part_of_a_period():
    from docket.intelligence.tables.plan import Aggregate as A

    r = months("average for the first half of the financial year", FY)
    avg = A(table="t", operation="average", column=f"{SPAN} / Apr", filters=[])
    plan, note, problem = ps.adjust(avg, r, FY)
    assert problem and "1 of the 6 months" in problem and note is None


def test_plans_that_do_not_read_month_columns_are_not_adjusted():
    r = months("total for the first half of the financial year", FY)
    other = Aggregate(table="t", operation="sum", column="Service", filters=[])
    assert not ps.touches_months(other, FY) and ps.adjust(other, r, FY) == (other, None, None)


@pytest.mark.parametrize("question,routed", [
    ("What did Parks and open spaces cost in September 2024?", True),
    ("What was the revenue in March?", True),
    ("What is the budget for libraries?", True),
    ("What does the lease say about subletting?", False),
    ("What is the notice period in the contract?", False),
])
def test_cost_questions_are_quantity_questions(question, routed):
    assert unified.quantity_intent(question) is routed


def _decide(question, *, entity_in_table):
    return unified.decide(
        question, named_gap=False, outside_scope=False, scope_ids=["v1"], named_groups=[], named_names=[], boundary_groups=[("v1",)],
        resolve_identity=lambda: None, eligible={"v1": "/lib/council_budget.pdf"}, has_structure=lambda v: True, has_tables=lambda v: True,
        quantity_evidence=lambda versions: entity_in_table)


def test_an_amount_question_over_a_stored_pdf_table_goes_to_the_table_engine_not_to_prose_reading():
    # MT07's phrasing names no operation ("cost"), and used to take the text route, where a model read a cell of a wide table chunk
    routed = _decide("What did Parks and open spaces cost in September 2024?", entity_in_table=True)
    assert routed.route == unified.ROUTE_TABLE
    # the route still needs a stored table that holds an entity the question names
    assert _decide("What did Parks and open spaces cost in September 2024?", entity_in_table=False).route != unified.ROUTE_TABLE
    assert _decide("What does the lease say about subletting?", entity_in_table=True).route != unified.ROUTE_TABLE


HALF = "Jan Feb Mar Apr May Jun".split()
ASKED = "units made by the lines in {}"


def captioned(line, sheet=None, columns=HALF):
    return {**table(columns, caption=(line,)), "sheet": sheet}


@pytest.mark.parametrize("line,sheet", [
    ("Table 1: Units by line, January to June 2025", None),
    # the form a spreadsheet stores: the caption inside its own sheet's row text
    ("Sheet: op | Row: 2 Table 1: Units by line, January to June 2025: Unit: units", "op"),
])
@pytest.mark.parametrize("period,expected", [
    ("January to March 2025", (1, 2, 3)), ("April to June 2025", (4, 5, 6)), ("January to June 2025", (1, 2, 3, 4, 5, 6)),
    ("the first quarter of 2025", (1, 2, 3)),
])
def test_a_caption_interval_covers_the_periods_inside_it(line, sheet, period, expected):
    r = months(ASKED.format(period), captioned(line, sheet))
    assert r.problem is None and r.months == expected


@pytest.mark.parametrize("caption,period", [
    ("January to March 2025", "January to June 2025"),   # narrower than the question, though the columns run to June
    ("January to March 2025", "February to May 2025"),   # partial overlap
    ("January to June 2025", "January to March 2024"),   # another year
    ("January to June 2025", "April to September 2025"),  # runs past the table
])
def test_a_caption_interval_never_covers_more_than_it_says(caption, period):
    r = months(ASKED.format(period), captioned(f"Table 1: Units by line, {caption}"))
    assert r.problem and not r.columns


def test_the_caption_of_another_sheet_establishes_nothing():
    other = captioned("Sheet: other | Row: 2 Table 1: Units by line, January to June 2025: Unit: units", "op")
    assert months(ASKED.format("January to March 2025"), other).problem


def test_a_partial_period_is_not_answered_by_group_or_listing():
    from docket.intelligence.tables.plan import GroupBy

    question = ASKED.format("January to March 2025")
    tbl = captioned("Table 1: Units by line, January to June 2025")
    r = months(question, tbl)
    grouped = GroupBy(table="t", operation="group", column="Jan", group_by="Service", aggregate="sum", pick="all", filters=[])
    plan, note, problem = ps.adjust(grouped, r, tbl, question)
    assert problem and "1 of the 3 months" in problem and note is None
