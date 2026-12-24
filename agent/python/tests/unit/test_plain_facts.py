"""The most basic path: one fact, plainly stated in a small file, is answered and not refused or replaced by quotation."""

import pytest
from test_audit_publication import ask

LEAVE = ("## Annual leave\nPermanent employees receive 18 days of paid annual leave each calendar year.\n"
         "Unused leave of up to 5 days may be carried into the next year.")
LOANS = "## Laptops\nA laptop loan lasts 30 days. The late fee is 5 GBP per day.\nLoans are approved by Maria Lopez."


@pytest.mark.parametrize("source,question,draft", [
    (LEAVE, "How many days of paid annual leave do permanent employees receive?",
     "Permanent employees receive 18 days of paid annual leave each calendar year LABEL."),
    ("Annual revenue was 500 GBP in 2024.", "What was annual revenue?", "Annual revenue was 500 GBP in 2024. LABEL"),
    (LOANS, "What is the late fee per day for a laptop?", "The late fee per day for a laptop is 5 GBP. LABEL"),
])
def test_a_plain_fact_is_answered(tmp_path, monkeypatch, source, question, draft):
    result, label, meta = ask(tmp_path, monkeypatch, source, draft, question)
    assert result.answer == draft.replace("LABEL", label), result.answer
    assert meta["answer_outcome"] == "complete" and not result.abstained


@pytest.mark.parametrize("source,question,draft", [
    ("The fee is 500 GBP each year.", "What is the monthly fee?", "The monthly fee is 500 GBP. LABEL"),
    ("Each week 18 parcels are sent.", "How many parcels are sent annually?", "18 parcels are sent each year. LABEL"),
    ("The buyer pays the seller 500 GBP.", "Who pays?", "The seller pays the buyer 500 GBP. LABEL"),
    ("The loan lasts 30 days and the grace period is 5 days.", "How long is the loan?",
     "The loan lasts 5 days and the grace period is 30 days. LABEL"),
])
def test_another_cadence_or_a_swapped_statement_is_still_not_published(tmp_path, monkeypatch, source, question, draft):
    result, label, _ = ask(tmp_path, monkeypatch, source, draft, question)
    assert result.answer != draft.replace("LABEL", label), result.answer


class _Passage:
    heading = "Laptops"

    def __init__(self, text):
        self.text = text


@pytest.mark.parametrize("claim,source,holds", [
    ("Maria Lopez approves laptop loans.", LOANS, True),
    ("Maria Lopez approves loans.", LOANS, True),
    ("Maria Lopez approves camera loans.", LOANS, False),
    ("Loans approve Maria Lopez.", LOANS, False),
    ("Maria Lopez rejects laptop loans.", LOANS, False),
    ("Maria Lopez approves laptop loans.", "Loans are not approved by Maria Lopez.", False),
    ("Maria Lopez approves loans.", "No loans are approved by Maria Lopez.", False),
    ("Maria Lopez approves loans.", "Loans are approved by Maria Lopez. However, laptops need a director.", False),
])
def test_an_active_sentence_stands_only_for_its_passive_source(claim, source, holds):
    from docket.intelligence.query.prose_support import _active_form

    assert _active_form(claim, _Passage(source)) is holds
