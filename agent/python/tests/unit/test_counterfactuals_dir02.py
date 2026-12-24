"""DIR-02 counterfactual fixtures, run on the DIR-01 engine (A0) and on the frozen A2P mechanism.

Each fixture changes ONE thing the answer must (not) depend on. A failure here is a finding, not something to loosen."""
from __future__ import annotations

import pytest

from docket.intelligence.tables.candidates import A0, A2P, generate, select
from test_candidates import record

VARIANTS = [pytest.param(A0, id="A0"), pytest.param(A2P, id="A2P")]


def go(question, *records, variant):
    by_id = {r["identity"]["evidence_version_id"]: r for r in records}
    gen = generate(question, by_id, list(by_id), variant=variant)
    return gen, select(gen)


def ledger(*, order=False, other_big=False, total_name="Total", other_name="Other"):
    cols = ["Item", total_name, other_name, "Cash"]
    rows = [["Wages", 500, 900 if other_big else 40, 460], ["Rent", 300, 700 if other_big else 20, 280]]
    if order:
        cols = [cols[0], *reversed(cols[1:])]
        rows = [[r[0], *reversed(r[1:])] for r in rows]
    return record(cols, rows, name="ledger.csv", version="vl")


def target(sel):
    return sel.candidate.features["targets"]


@pytest.mark.parametrize("variant", VARIANTS)
@pytest.mark.parametrize("kw", [{}, {"order": True}, {"other_big": True}], ids=["base", "reordered", "values-swapped"])
def test_total_versus_other(variant, kw):
    _, tot = go("What is the Total of Wages?", ledger(**kw), variant=variant)
    assert tot.status == "selected" and target(tot) == ["Total"]
    _, oth = go("What is the Other of Wages?", ledger(**kw), variant=variant)
    assert oth.status == "selected" and target(oth) == ["Other"]


@pytest.mark.parametrize("variant", VARIANTS)
def test_unfamiliar_headers_are_used_when_named_and_never_guessed_when_not(variant):
    rec = record(["Zq Item", "Vrk Qty", "Plm Cost"], [["Alpha", 3, 10], ["Beta", 4, 20]], name="odd.csv", version="vo")
    _, sel = go("What is the Plm Cost of Beta?", rec, variant=variant)
    assert sel.status == "selected" and target(sel) == ["Plm Cost"] and sel.candidate.plan.filters[0].value == "Beta"
    _, sel = go("What is the Revenue of Beta?", rec, variant=variant)  # a measure no header or value carries
    assert sel.status != "selected"


@pytest.mark.parametrize("variant", VARIANTS)
def test_incorrect_measure_is_not_answered_from_a_neighbouring_column(variant):
    rec = ledger()
    _, sel = go("What is the Net profit of Wages?", rec, variant=variant)
    assert sel.status != "selected"


@pytest.mark.parametrize("variant", VARIANTS)
def test_incompatible_periods_are_not_combined_or_substituted(variant):
    rec = record(["Region", "2023", "2024"], [["North", 10, 12], ["South", 20, 25]], name="yr.csv", version="vy")
    _, sel = go("What is the 2024 of North?", rec, variant=variant)
    assert sel.status == "selected" and target(sel) == ["2024"]
    _, sel = go("What is the 2031 of North?", rec, variant=variant)
    assert sel.status == "unresolved"  # the period is not in the table: no other year is offered instead
    _, sel = go("What is the 2022 of North?", rec, variant=variant)
    assert sel.status == "unresolved"


@pytest.mark.parametrize("variant", VARIANTS)
def test_absent_entity_never_returns_another_row(variant):
    rec = ledger()
    gen, sel = go("What is the Total of Utilities?", rec, variant=variant)
    assert sel.status == "unresolved" and gen.candidates == []


@pytest.mark.parametrize("variant", VARIANTS)
def test_changed_values_do_not_change_the_program(variant):
    a = go("What is the Cash of Rent?", ledger(), variant=variant)[1]
    b = go("What is the Cash of Rent?", ledger(other_big=True), variant=variant)[1]
    assert a.status == b.status == "selected" and a.candidate.signature == b.candidate.signature


@pytest.mark.parametrize("variant", VARIANTS)
def test_repeated_labels_in_two_documents_stay_ambiguous_without_a_discriminator(variant):
    one = record(["Item", "Amount"], [["Wages", 1]], name="a.csv", version="va")
    two = record(["Item", "Amount"], [["Wages", 2]], name="b.csv", version="vb")
    _, sel = go("What is the Amount of Wages?", one, two, variant=variant)
    assert sel.status == "ambiguous"
