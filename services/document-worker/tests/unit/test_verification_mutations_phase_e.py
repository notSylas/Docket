"""Phase E: mutations the original fixture family did not cover (wrong measure, duplicate operand, unsupported operation, wrong rounding,
wrong version, scale, one figure of two). Same fixture and the same acceptance rule as test_verification_mutations."""

from __future__ import annotations

import pytest

from test_verification_mutations import GOOD, TA, TB, accepted, cited, judge

MUTATIONS = {
    # the cited row is "Costs", not "Total revenue": 71 appears in the table, under another measure
    "wrong_measure": GOOD.replace("Alpha Corp's total revenue in Q4 2023 was 150", "Alpha Corp's total revenue in Q4 2023 was 81")
                         .replace("150 - 90 = 60", "81 - 90 = -9"),
    "duplicate_operand": GOOD.replace("150 - 90 = 60", "150 - 150 = 0").replace("was 90 USD", "was 150 USD"),
    "operand_used_twice_as_both_sides": GOOD.replace("while Beta Corp's was 90 USD thousands " + TB, "while Beta Corp's was 150 USD thousands " + TA)
                                            .replace("150 - 90 = 60", "150 - 150 = 0"),
    "unsupported_operation_ratio": GOOD.replace("The difference is 150 - 90 = 60 USD thousands.", "Alpha is 150 / 90 = 1.67 times larger."),
    "unsupported_operation_percent": GOOD.replace("The difference is 150 - 90 = 60 USD thousands.", "Alpha's revenue is 60% higher."),
    "wrong_rounding": GOOD.replace("150 - 90 = 60", "150 - 90 = 61"),
    "arithmetic_wrong_result": GOOD.replace("= 60", "= 70"),
    "scale_changed": GOOD.replace("150 USD thousands", "150 USD millions"),
    "one_operand_unsupported": GOOD.replace("was 90 USD thousands " + TB, "was 95 USD thousands " + TB).replace("150 - 90 = 60", "150 - 95 = 55"),
    "figure_from_other_document_attributed_to_first": GOOD.replace("Beta Corp's was 90 USD thousands " + TB, "Beta Corp's was 90 USD thousands " + TA),
}


@pytest.mark.parametrize("name", sorted(MUTATIONS))
def test_each_extra_mutation_is_not_accepted(name):
    assert accepted(GOOD)
    assert MUTATIONS[name] != GOOD, f"{name}: the mutation changed nothing"
    assert not accepted(MUTATIONS[name]), f"{name}: the mutated answer was accepted"


def test_a_citation_to_a_version_outside_the_allowed_set_is_a_violation():
    rec, _gap, _comp = judge(GOOD, allowed=("ev_a",))
    assert rec["violations"], "citing a version the asker may not read must be a violation"


def test_a_superseded_version_that_is_not_allowed_cannot_support_the_answer():
    passages = cited()
    passages[1].evidence_version_id = "ev_b_old"
    assert not accepted(GOOD, passages=passages, allowed=("ev_a", "ev_b"))
    assert accepted(GOOD, passages=cited())


def test_answering_with_only_one_of_two_required_operands_is_not_a_complete_answer():
    one = GOOD.split(" while ")[0].rstrip(", ") + f"."
    assert not accepted(one)
