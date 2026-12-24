"""A rule stated for a range covers the labelled value inside it; the hedge is replaced by the quoted clause (invented text)."""
from docket.intelligence.query import range_clause as rc

NOTICE = ("chk_1", "Resignation. Employees at Grade 5 and above must give 3 months notice of resignation. Other staff give 1 month.")
LABEL = {"chk_1": "[handbook.pdf #chk_1]"}.get
HEDGE = "The context does not specify the notice period for Grade 6 employees. However, it mentions Grade 5 and above."


def test_a_value_inside_an_open_range_is_covered_and_the_hedge_is_replaced_by_the_quoted_clause():
    q = "How much notice must a Grade 6 employee give when resigning?"
    out = rc.repair(q, HEDGE, [NOTICE], LABEL)
    assert out and "Employees at Grade 5 and above must give 3 months notice" in out and "[handbook.pdf #chk_1]" in out
    assert "lies in the range" in out
    assert "Grade 5 and above" in rc.model_note(q, [NOTICE], LABEL)


def test_a_value_outside_the_range_is_not_covered():
    q = "How much notice must a Grade 4 employee give when resigning?"
    assert rc.covering(q, [NOTICE]) == [] and rc.repair(q, HEDGE, [NOTICE], LABEL) is None and rc.model_note(q, [NOTICE], LABEL) == ""


def test_an_answer_that_does_not_hedge_is_left_alone():
    q = "How much notice must a Grade 6 employee give when resigning?"
    assert rc.repair(q, "A Grade 6 employee gives 3 months [handbook.pdf #chk_1].", [NOTICE], LABEL) is None


def test_closed_and_lower_ranges_and_other_labels():
    band = ("c2", "Band 2 or below accrue 20 days leave. Bands 3 to 5 accrue 25 days. Band 6 and above accrue 30 days.")
    assert [r[2] for r in rc.covering("How many days leave does Band 4 get?", [band])] == ["Bands 3 to 5"]
    assert [r[2] for r in rc.covering("How many days leave does Band 2 get?", [band])] == ["Band 2 or below"]
    assert [r[2] for r in rc.covering("How many days leave does Band 7 get?", [band])] == ["Band 6 and above"]


def test_two_different_covering_clauses_assert_nothing():
    clash = ("c3", "Staff at Grade 5 and above give 3 months notice. Staff at Grade 6 and above give 6 months notice.")
    assert rc.one_clause("What notice does Grade 7 give?", [clash]) is None


def test_a_question_naming_two_values_or_none_is_not_read():
    assert rc.asked("Compare Grade 5 and Grade 6 notice") is None and rc.asked("What is the notice period?") is None
