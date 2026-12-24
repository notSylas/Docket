"""Generalisation probes: the recovery mechanisms against wording and layouts the development cases never used.

Every table, passage and question here is invented. Positive cases must resolve; negative cases must refuse or stay
unattached. Nothing is keyed to a question id, document or expected value."""
from types import SimpleNamespace as NS

import pytest

from docket.intelligence.query.range_clause import covering, one_clause
from docket.intelligence.query.reattribution import reattribute
from docket.intelligence.tables import period_scope as ps
from docket.intelligence.tables.completeness import missing_measures
from docket.intelligence.tables.periods import month_list_incomplete
from docket.intelligence.tables.plan import ColumnsSum
from docket.intelligence.tables.units import declaration_statements, read_date

FISCAL = "Apr May Jun Jul Aug Sep Oct Nov Dec Jan Feb Mar".split()
CALENDAR = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def table(months, caption=(), prefix=None):
    cols = [{"id": "c0", "name": "Service", "header_path": ["Service"]}]
    for i, m in enumerate(months, 1):
        cols.append({"id": f"c{i}", "name": f"{prefix} / {m}" if prefix else m, "header_path": [prefix, m] if prefix else [m]})
    return {"columns": cols, "rows": [], "caption_lines": list(caption)}


CAL = table(CALENDAR, ("Visits by month, 2024",))
CAL_TOTAL = table(CALENDAR + ["Total"], ("Visits by month, 2024",))
FY_ENDING = table(FISCAL, ("Year ending 31 March 2025", "Amounts in thousands"))
FY_LABEL = table(FISCAL, ("FY2025 monthly revenue, April-March",))
FY_SPAN = table(FISCAL, prefix="Month (financial year 2024/25: April 2024 to March 2025)")
NO_MARCH = table([m for m in CALENDAR if m != "Mar"], ("2024",))
NO_FY = table(FISCAL)


# ------------------------------------------------------------------------------------------------------ period scope
@pytest.mark.parametrize("question,tbl,months", [
    ("total for the first six months", CAL, (1, 2, 3, 4, 5, 6)),
    ("total for the first 3 months", CAL, (1, 2, 3)),
    ("total for the three months ending June", CAL, (4, 5, 6)),
    ("total for the half year to June", CAL, (1, 2, 3, 4, 5, 6)),
    ("total January to June", CAL, (1, 2, 3, 4, 5, 6)),
    ("total, year to date through March", CAL, (1, 2, 3)),
    ("total for the first quarter", CAL, (1, 2, 3)),
    ("total for the fourth quarter", CAL, (10, 11, 12)),
    ("total for the final quarter of the year", CAL, (10, 11, 12)),
    ("total for H1 of the year ending 31 March 2025", FY_ENDING, (4, 5, 6, 7, 8, 9)),
    ("total for Q3 of FY2025", FY_LABEL, (10, 11, 12)),
    ("total for the second half of FY2025", FY_LABEL, (10, 11, 12, 1, 2, 3)),
    ("total in Q3 of the fiscal year", FY_SPAN, (10, 11, 12)),
    ("total for the six months ended September 2024", FY_SPAN, (4, 5, 6, 7, 8, 9)),
])
def test_period_expressions_resolve_to_exactly_their_months(question, tbl, months):
    r = ps.resolve(question, tbl)
    assert r is not None and r.problem is None and r.months == months, (question, r and r.problem)
    assert len(r.columns) == len(months)


@pytest.mark.parametrize("question,tbl,fragment", [
    ("total for Q1", NO_MARCH, "march"),
    ("total January through April", NO_MARCH, "march"),
    ("total for the last three months", CAL, "today"),
    ("total for the six months ending March", CAL, "across the end"),       # Oct..Mar is two calendar years in a one-year table
    ("total between October and January", CAL, "across the end"),
    ("total for H1 of the financial year", NO_FY, "fiscal calendar"),
    ("total for H1 2023", CAL, "2023"),
    ("year to date total", CAL, "needs an end"),
])
def test_uncovered_or_unplaceable_periods_refuse_and_name_why(question, tbl, fragment):
    r = ps.resolve(question, tbl)
    assert r is not None and r.problem and fragment in r.problem, (question, r and r.months)
    assert not r.columns


def test_a_quarter_over_a_stated_fiscal_year_is_ambiguous_not_guessed():
    for tbl in (FY_SPAN, FY_ENDING):
        r = ps.resolve("total for Q3", tbl)
        assert r.code == "ambiguous_column" and not r.columns


def test_first_quarter_is_not_read_as_a_fiscal_quarter_by_its_first_letter():
    assert ps.requested("total for the first quarter").fiscal is None


def test_a_total_column_is_never_added_to_the_months_it_already_contains():
    plan = ColumnsSum(table="t", operation="columns_sum", columns=["Jan", "Feb", "Total"])
    assert ps.mixes_rollup_with_months(plan, CAL_TOTAL) == ["Total"]
    alone = NS(operation="sum", columns=None, column="Total")
    assert ps.mixes_rollup_with_months(alone, CAL_TOTAL) == []
    months_only = ColumnsSum(table="t", operation="columns_sum", columns=["Jan", "Feb"])
    assert ps.mixes_rollup_with_months(months_only, CAL_TOTAL) == []


@pytest.mark.parametrize("months,question,fiscal_start,incomplete", [
    (["Jan", "Feb", "Mar", "Apr", "May", "Jun"], "total for the first six months", None, False),
    (["Jan", "Feb", "Mar", "Apr", "May"], "total for the first six months", None, True),
    (["Apr", "May", "Jun"], "total for the three months ending June", None, False),
    (["Jan", "Feb", "Mar"], "total for the first quarter", None, False),
    (["Oct", "Nov", "Dec"], "total for the fourth quarter", None, False),
    (["Jan", "Feb", "Mar"], "year to date through March", None, False),
    (["Apr", "May", "Jun", "Jul", "Aug", "Sep"], "first half of the financial year", 4, False),
    (["Jan", "Feb", "Mar", "Apr", "May", "Jun"], "first half of the financial year", 4, True),
    (["Apr", "May", "Jun", "Jul", "Aug", "Sep"], "first half of the financial year", None, True),   # fiscal calendar unknown
    (["Jul", "Aug", "Sep"], "Q3", 4, False),                                                          # unqualified: either calendar
    (["Oct", "Nov", "Dec"], "Q3", 4, False),
    (["Jul", "Aug"], "Q3", 4, True),
])
def test_month_rows_are_checked_against_the_same_period_grammar(months, question, fiscal_start, incomplete):
    assert month_list_incomplete(months, question, fiscal_start) is incomplete


# ------------------------------------------------------------------------------------------------------ re-attribution
def ev(cid, version, text):
    return NS(chunk_id=cid, text=text, evidence_version_id=version, source_display_name="d", citation_label=f"[d #{cid}]")


HEAD = ev("a", "v1", "Libraries budget summary.")
ASK = "What is the Libraries figure?"


def attached(text, answer="The Libraries figure is 208.\n[d #a]", question=ASK, other=()):
    _, added = reattribute(answer, [HEAD], [HEAD, ev("b", "v1", text), *other], question)
    return [a.chunk_id for a in added]


@pytest.mark.parametrize("text", [
    "| Libraries | 208 |", "Libraries: 208.", "Libraries | $208", "| Libraries | 208.0 |"])
def test_a_figure_printed_whole_is_attributed(text):
    assert attached(text) == ["b"], text


@pytest.mark.parametrize("text", [
    "Libraries | 2,080", "Libraries | 1208", "Libraries | 20,8", "Libraries | 2 080", "Libraries | 208.5", "Libraries | 1.208",
    "Libraries | 208,000", "Ref 12-208 Libraries", "Libraries ID 208/2025", "Libraries | 0208", "Libraries page 208", "Libraries code A208",
    "Libraries | 208%", "Libraries | 208 percent", "Libraries | $208m",
])
def test_a_figure_that_is_part_of_another_number_or_an_identifier_or_a_percent_is_never_attributed(text):
    assert attached(text) == [], text


def test_a_percent_is_attributed_only_to_a_percent_and_an_absolute_only_to_an_absolute():
    assert attached("Libraries share | 208%", answer="The Libraries share is 208%.\n[d #a]") == ["b"]
    assert attached("Libraries | 208", answer="The Libraries share is 208%.\n[d #a]") == []


def test_two_passages_printing_the_figure_attribute_the_one_with_the_entity_and_none_when_it_is_a_tie():
    parks = ev("c", "v1", "| Parks | 208 |")
    assert attached("| Libraries | 208 |", other=[parks]) == ["b"]
    assert attached("| Libraries | 208 |", answer="The figure is 208.\n[d #a]", question="What is the figure?", other=[parks]) == []
    assert attached("| Museums | 208 |", other=[parks]) == []


def test_a_passage_of_an_uncited_document_is_not_used():
    other_doc = ev("z", "v9", "| Libraries | 208 |")
    _, added = reattribute("The Libraries figure is 208.\n[d #a]", [HEAD], [HEAD, other_doc], ASK)
    assert added == []


# ------------------------------------------------------------------------------------------------------ combined columns
def _gaps(question, columns, read):
    t = {"id": "t1", "columns": [{"id": f"c{i}", "name": n} for i, n in enumerate(columns)],
         "rows": [{"cells": [{"column_id": f"c{i}", "value": "10", "value_type": "number"} for i in range(len(columns))]}]}
    records = {"v1": {"identity": {"file_name": "x.csv"}, "tables": [t]}}
    parts = [{"table": {"evidence_version_id": "v1", "table_id": "t1"}, "operands": [{"column": read}], "filters": []}]
    return missing_measures(question, records, parts, [{"v1"}])


COLS = ["Month", "Energy", "Maintenance", "Energy and maintenance"]


def test_a_combined_column_covers_the_measures_only_when_the_question_names_all_of_them():
    assert _gaps("What was energy and maintenance?", COLS, "Energy and maintenance") == []
    assert _gaps("What were energy and maintenance costs?", COLS, "Energy and maintenance") == []


@pytest.mark.parametrize("question", ["What was the energy?", "What was maintenance?", "What was energy in total?"])
def test_a_combined_column_does_not_answer_a_question_about_one_measure(question):
    assert _gaps(question, COLS, "Energy and maintenance") != []


@pytest.mark.parametrize("name", ["Energy minus maintenance", "Energy to maintenance ratio", "Energy / maintenance",
                                  "Energy excluding maintenance", "Energy vs maintenance", "Energy share of maintenance"])
def test_a_column_that_is_not_a_sum_never_covers_the_measures_it_names(name):
    cols = ["Month", "Energy", "Maintenance", name]
    assert _gaps("What was energy and maintenance?", cols, name) != []


def test_a_look_alike_header_with_an_unknown_second_measure_covers_nothing():
    cols = ["Month", "Energy", "Maintenance", "Energy plus Lighting"]
    assert _gaps("What was energy?", cols, "Energy plus Lighting") != []
    assert _gaps("What was the profit?", ["Month", "Revenue", "Cost", "Profit", "Revenue and cost"], "Revenue and cost") == ["Profit"]


# ------------------------------------------------------------------------------------------------------ range clauses
def clause(question, *passages):
    found = one_clause(question, [("c", p) for p in passages])
    return None if found is None else found[2]


@pytest.mark.parametrize("question,passage", [
    ("What notice for Grade 6?", "Employees at Grade 5 and above must give 3 months notice."),
    ("What notice for Grade 5?", "Employees at Grade 5 and above must give 3 months notice."),
    ("What notice for grade 6?", "Staff at grade 5 and above give 3 months notice."),
    ("What notice for Grade 6?", "Grade 5 or higher must give 3 months notice."),
    ("What notice for Grade 6?", "Grade 5+ must give 3 months notice."),
    ("What notice for Grade 6?", "Above Grade 5: 3 months notice."),
    ("What notice for Grade 6?", "More than Grade 5 give 3 months notice."),
    ("What notice for Grade 7?", "Grades between 5 and 8 give 3 months notice."),
    ("What notice for Grade 6?", "Grade 5 to 8: 3 months notice."),
    ("What leave for Band 2?", "Band 2 or below receive 10 days."),
    ("What leave for Level 3?", "Levels 1-4 receive 10 days."),
    ("What leave for Tier 2?", "Up to Tier 3 receive 10 days."),
])
def test_a_range_that_holds_the_value_is_found(question, passage):
    assert clause(question, passage) is not None, (question, passage)


def test_the_same_clause_repeated_is_still_one_clause():
    same = "Employees at Grade 5 and above must give 3 months notice."
    assert clause("What notice for Grade 6?", same, same) is not None


@pytest.mark.parametrize("question,passages", [
    ("What notice for Grade 4?", ["Employees at Grade 5 and above must give 3 months notice."]),
    ("What notice for Grade 5?", ["Above Grade 5: 3 months notice."]),
    ("What notice for Grade 3?", ["Tier 5 to 3 give 3 months notice."]),
    ("What leave for Tier 3?", ["Up to Tier 3 receive 10 days."]),
    ("What notice for Grade 9?", ["Grades between 5 and 8 give 3 months."]),
    ("What notice for Grade 6?", ["Grade 5 and above give 3 months. Grade 6 and above give 6 months."]),                     # conflicting
    ("What notice for Grade 6?", ["Grade 3 and above give 1 month, but Grade 5 and above give 3 months."]),                    # conflicting, one sentence
    ("What notice for Grade 6?", ["Grades 3 to 6 give 1 month.", "Grade 5 and above give 3 months."]),                         # overlapping, differ
    ("What notice for Grade 6?", ["Grade 5 and Band 7 and above give 3 months."]),                                              # mixed labels
    ("What notice for Grade 6 and Grade 7?", ["Grade 5 and above give 3 months."]),                                             # two values
    ("What notice for Grade 6 in the Sales team?", ["Grade 5 and above in Engineering give 3 months."]),                        # other scope
])
def test_a_range_that_does_not_hold_the_value_or_conflicts_asserts_nothing(question, passages):
    assert clause(question, *passages) is None, (question, passages)


# ------------------------------------------------------------------------------------------------------ unit declarations
def decl(text):
    return [(d["currency"], d["scale"], d["measure"], d["percent"], d.get("applies_to")) for d in declaration_statements(text, "t")]


def test_declarations_read_scales_currencies_and_measures_in_other_words():
    assert decl("Amounts stated in USD thousands")[0][:2] == (["USD"], ["thousands"])
    assert decl("Figures are expressed in EUR millions")[0][:2] == (["EUR"], ["millions"])
    assert decl("Unit: points")[0][2] == ["points"]
    assert decl("Scores are in points.")[0][2:5] == (["points"], False, ["score"])
    assert decl("Intervals are given in operating hours.")[0][2] == ["hours"]


@pytest.mark.parametrize("text", ["Figures are NOT in thousands", "Amounts are not in millions of euros", "Not in thousands"])
def test_a_negated_declaration_states_no_unit(text):
    assert decl(text) == []


def test_two_clauses_with_their_own_subjects_are_not_merged_into_one_table_wide_unit():
    got = decl("Prices in GBP, volumes in thousands of units")
    assert len(got) == 2
    assert {tuple(g[4]) for g in got} == {("price",), ("volume",)}
    assert [g for g in got if g[4] == ["price"]][0][1] == []          # the scale belongs to the volumes only
    assert [g for g in got if g[4] == ["volume"]][0][0] == []         # the currency belongs to the prices only


# ------------------------------------------------------------------------------------------------------ dates
def date_of(text):
    d = read_date({"value": text, "value_type": "text"})
    return None if d is None else d.isoformat()


@pytest.mark.parametrize("text,iso", [
    ("2025-03-14", "2025-03-14"), ("14 March 2025", "2025-03-14"), ("14-Mar-2025", "2025-03-14"), ("Mar 14 2025", "2025-03-14"),
    ("2025/03/14", "2025-03-14"), ("14/03/2025", "2025-03-14"), ("12/31/2025", "2025-12-31"), ("14.03.2025", "2025-03-14"),
    ("Friday, 14 March 2025", "2025-03-14"), ("2025-03-14T10:00:00", "2025-03-14"), ("14th of March 2025", "2025-03-14"),
    ("29 February 2024", "2024-02-29"), ("14 Sept 2025", "2025-09-14"),
])
def test_unambiguous_dates_are_read(text, iso):
    assert date_of(text) == iso


@pytest.mark.parametrize("text", ["03/04/2025", "12/12/2025", "3/4/25", "14 Mar 25", "Mar-25", "March 2025", "29 February 2025",
                                  "30 Feb 2024", "20250314", "31/04/2025", "soon"])
def test_ambiguous_or_impossible_dates_are_never_read(text):
    assert date_of(text) is None
