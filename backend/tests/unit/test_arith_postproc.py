from decimal import Decimal

import pytest

from docket.services.query import arith
from docket.services.query.arith import parse_number, postprocess

T = "[f.pdf #c1]"


@pytest.mark.parametrize("raw,want", [
    ("$1,234.50", "1234.50"), ("(1,234)", "-1234"), ("12.5%", "12.5"), ("1.2 million", "1200000"),
    ("-45", "-45"), ("3,000", "3000"), ("2.5bn", "2500000000"),
])
def test_parse_number(raw, want):
    assert parse_number(raw) == Decimal(want)


def test_ratio_notation_gets_decimal():
    out, info = postprocess("What is the ratio of A to B?", f"The ratio is 850:650 = 17:13 {T}")
    assert info["applied"] and "1.31" in out and out.startswith("The ratio is 850:650 = 17:13")
    assert out.rstrip().endswith(T)


def test_inline_unevaluated_expression():
    out, info = postprocess("growth?", f"Growth was (120 - 100) / 100 {T}")
    assert "= 0.2" in out and info["applied"]


def test_evaluated_expression_untouched():
    a = f"Revenue rose (120 - 100) / 100 = 20% {T}"
    assert postprocess("growth?", a) == (a, {"applied": False})


def test_correct_percent_answer_untouched():
    a = f"Net sales increased 20% from 100 to 120 {T}"
    assert postprocess("What was the percentage change in net sales?", a)[0] == a


def test_percent_change_computed_from_operands():
    out, info = postprocess("What was the percentage change in sales?",
                            f"Sales went from $1,200 million to $1,500 million {T}")
    assert "25%" in out and info["applied"]


def test_percent_of_total():
    out, _ = postprocess("What percentage of the total was marketing?",
                         f"Marketing was 150 out of a total of 600 {T}")
    assert "25%" in out


def test_ratio_from_operands_and_parentheses_negatives():
    out, _ = postprocess("What is the ratio of debt to equity?", f"Debt is 850 and equity is 650 {T}")
    assert "1.31" in out
    out2, _ = postprocess("What is the difference?", f"Values (1,200) and 300 {T}")
    assert "1,500" in out2


def test_abstention_and_no_numbers_untouched():
    ab = "I don't know based on the available evidence."
    assert postprocess("ratio?", ab)[0] == ab
    a = f"The ratio is high {T}"
    assert postprocess("ratio?", a)[0] == a


def test_dates_ranges_and_citation_digits_not_operands():
    a = f"The term is 2020-2021 {T} and the section 3 - 4 applies [f.pdf #c22]"
    assert postprocess("What is the term?", a)[0] == a
    b = f"Contract signed on 12/05/2020 {T}"
    assert postprocess("When was it signed?", b)[0] == b


def test_division_by_zero_safe():
    a = f"Ratio 5:0 {T}"
    assert postprocess("ratio?", a)[0] == a


def test_three_operands_not_guessed():
    a = f"Values were 10, 20 and 30 {T}"
    assert postprocess("What is the ratio?", a)[0] == a


def test_service_flag(monkeypatch):
    from qs_harness import ScriptGateway, ev, make_service

    ch = [ev(0, "debt 850 equity 650")]
    for flag, expect in (("on", True), ("off", False)):
        gw = ScriptGateway("Ratio 850:650 = 17:13 [doc.txt #c0]")
        res = make_service(monkeypatch, ch, gw, arith_postproc=flag)._ask_fast("What is the ratio of debt to equity?")
        assert ("1.31" in res.answer) is expect
        assert res.citations and not res.abstained
