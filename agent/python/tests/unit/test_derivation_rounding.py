"""A correctly rounded (or explicitly truncated) division of cited operands is supported by derivation; a wrong one never is.

Invented fixture modelled on the MP10 failure shape: 67,446 / 612 = 110.20588235...; the model wrote the intermediate as
"110.2057..." (a wrong last digit: the truncation is 110.2058) and the rounded 110.21. Rounding or truncation never excuses a
wrong calculation: each mutation below must stay rejected. No model call.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest

from docket.intelligence.query import citation_audit, derivation

COUNTS = "## Activity 2024\nThe Trust operated 612 general and acute beds on average during 2024.\n"
TABLE = "| Division | Q1 | Q2 | Q3 | Q4 | Year 2024 |\n|---|---|---|---|---|---|\n| Trust total | 16,621 | 17,051 | 16,856 | 16,918 | 67,446 |\n"
Q = "What is the average number of admissions per available bed in 2024, rounded to two decimal places?"


def passages(with_table=True):
    out = [SimpleNamespace(text=COUNTS, source_display_name="r.pdf", citation_label="[r.pdf #c1]", chunk_id="c1", evidence_version_id="e", heading="h", location="p1")]
    if with_table:
        out.append(SimpleNamespace(text=TABLE, source_display_name="r.pdf", citation_label="[r.pdf #c2]", chunk_id="c2", evidence_version_id="e", heading="h", location="p1"))
    return out


def audit(answer, with_table=True, question=Q):
    ps = passages(with_table)
    return citation_audit.audit(answer, ps, allowed_version_ids=None, question=question, retrieved=[(p.chunk_id, p.text) for p in ps])


def answer(*, ops="67,446 admissions ÷ 612 beds", mid="110.2058...", final="110.21", unit="admissions per bed"):
    return (f"The Trust had {ops.split(' ÷ ')[0]} in 2024 [r.pdf #c2] and 612 beds on average [r.pdf #c1].\n\n"
            f"Dividing: {ops} = {mid}\n\nRounded to two decimal places this is {final} {unit}.")


def ok(a, **kw):
    rec = audit(a, **kw)
    return not rec["violations"], rec


@pytest.mark.parametrize("mid,final", [
    ("110.2058...", "110.21"),       # truncation shown with an explicit continuation mark
    ("110.2058\u2026", "110.21"),    # the same with the ellipsis character
    ("110.2059", "110.21"),          # the intermediate correctly rounded to four places
    ("110.206", "110.21"),           # three places
    ("110.2", "110.2"),              # one place, stated and displayed consistently
    ("110.2058823529", "110.21"),
])
def test_correct_rounding_or_marked_truncation_of_cited_operands_is_supported(mid, final):
    good, rec = ok(answer(mid=mid, final=final))
    assert good, rec["violations"]
    dv = [d for d in rec["checked"]["derivations"] if d["value"] == final or d["value"] == mid.rstrip(".\u2026")]
    assert dv and dv[0]["operation"] == "ratio"
    assert {o["value"] for o in dv[0]["operands"]} == {"67446", "612"} and all(o["from"] == "passage" for o in dv[0]["operands"])


def test_the_derivation_record_keeps_the_exact_operands_the_precision_and_the_rounding_policy():
    _good, rec = ok(answer(mid="110.2058..."))
    by_value = {d["value"]: d for d in rec["checked"]["derivations"]}
    assert by_value["110.2058"]["rounding"] == "truncated" and by_value["110.2058"]["displayed_decimals"] == 4
    assert by_value["110.21"]["rounding"] == "rounded" and by_value["110.21"]["displayed_decimals"] == 2


MUTATIONS = {
    "off_by_one_last_digit_truncation": dict(mid="110.2057..."),       # the original MP10 intermediate
    "off_by_one_last_digit_rounding": dict(mid="110.2060"),
    "truncation_without_a_mark": dict(mid="110.2058"),                 # a truncated figure is not a correct rounding
    "wrong_rounding_direction_down": dict(final="110.20"),
    "wrong_rounding_direction_up": dict(final="110.22"),
    "wrong_precision_digit": dict(final="110.31"),
    "wrong_operand": dict(ops="67,446 admissions ÷ 621 beds", mid="108.6087...", final="108.61"),
    "wrong_operation_product": dict(ops="67,446 admissions × 612 beds", mid="110.2058...", final="110.21"),
    "wrong_operation_difference": dict(ops="67,446 admissions - 612 beds", mid="110.2058...", final="110.21"),
}


@pytest.mark.parametrize("name", sorted(MUTATIONS))
def test_rounding_never_excuses_a_wrong_calculation(name):
    good, _ = ok(answer(**MUTATIONS[name]))
    assert not good, name


def test_the_original_intermediate_alone_is_reported_with_its_figure():
    _good, rec = ok(answer(mid="110.2057..."))
    assert rec["checked"]["unsupported_figures"] == ["110.2057"]


def test_an_operand_that_is_not_cited_is_not_a_source():
    good, _ = ok(answer(), with_table=False)  # the 67,446 table passage is not among the cited passages
    assert not good


def test_a_wrong_unit_is_not_accepted():
    good, _ = ok(answer(unit="GBP per bed").replace("110.21 GBP", "£110.21"))
    assert not good


def test_truncation_flag_is_read_only_from_a_continuation_mark():
    occ = lambda t: [o.truncated for o in derivation.occurrences(t)]
    assert occ("is 110.2058... ok") == [True] and occ("is 110.2058\u2026") == [True] and occ("is 110.2058.") == [False]
    assert occ("is 110.2058 and more") == [False]
    assert derivation._rounds_to(Decimal("110.2058823"), Decimal("110.2058"), 4, truncated=True)
    assert not derivation._rounds_to(Decimal("110.2058823"), Decimal("110.2058"), 4)
    assert not derivation._rounds_to(Decimal("110.2058823"), Decimal("110.2057"), 4, truncated=True)
