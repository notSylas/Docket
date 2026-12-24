"""Splitting answers into claims and associating citation tags."""

from __future__ import annotations

from docket.prompts.shared import ABSTENTION_PHRASE
from docket.intelligence.verification.extraction import extract_claims
from docket.intelligence.verification.models import ClaimKind

A = "[Master Agreement.pdf #chk_aaaa1111]"
B = "[Other Doc.pdf #chk_bbbb2222]"


def test_abstention_has_no_claims():
    assert extract_claims(ABSTENTION_PHRASE) == []
    assert extract_claims("") == []


def test_each_sentence_gets_its_own_tags():
    claims = extract_claims(f"The fee is $5,000 per year. {A} The term is three (3) years. {B}")
    assert [c.citation_labels for c in claims] == [(A,), (B,)]
    assert all(c.citation_scope == "sentence" for c in claims)
    assert "[" not in claims[0].text


def test_tag_contains_periods_and_spaces_without_splitting():
    claims = extract_claims(f"The agreement is governed by New York law. {A}")
    assert len(claims) == 1 and claims[0].citation_labels == (A,)


def test_tag_on_its_own_line_attaches_to_previous_sentence():
    claims = extract_claims(f"The fee is $5,000 per year.\n{A}")
    assert len(claims) == 1 and claims[0].citation_labels == (A,)


def test_uncited_sentence_inherits_block_then_answer():
    claims = extract_claims(f"The fee is $5,000 per year. The term is three years. {A}\n\nAn extra unrelated sentence here.")
    assert claims[0].citation_scope == "block" and claims[0].citation_labels == (A,)
    assert claims[2].citation_scope == "answer" and claims[2].citation_labels == (A,)


def test_abbreviations_and_quotes_do_not_split():
    text = f'Acme Inc. shall pay Beta Corp. a fee. {A} The clause says "Payment is due. Late fees apply." {A}'
    claims = extract_claims(text)
    assert len(claims) == 2
    assert claims[0].text.startswith("Acme Inc. shall pay Beta Corp.")
    assert "Late fees apply." in claims[1].text


def test_bullets_split_and_lead_in_is_not_a_claim():
    claims = extract_claims(f"Specifically:\n- The fee is $5 per unit. {A}\n- The term is two years. {B}")
    assert [c.citation_labels for c in claims] == [(A,), (B,)]


def test_kinds():
    kinds = {c.text: c.kind for c in extract_claims(
        "The agreement is governed by the laws of the State of Texas. "
        "The effective date is March 15, 2022. "
        "The fee is $5,000 per year. "
        "Nothing in it permits assignment. "
        "Termination is allowed unless the other party objects. "
        "The agreement is with Skype Communications, S.A. as the supplier."
    )}
    values = list(kinds.values())
    assert values[0] is ClaimKind.GOVERNING_LAW and values[1] is ClaimKind.DATE and values[2] is ClaimKind.NUMBER
    assert ClaimKind.NEGATION in values and ClaimKind.EXCEPTION in values and ClaimKind.PARTY in values


def test_describe_fields():
    claim = extract_claims("The effective date is March 15, 2022.")[0]
    assert claim.attribute == "date" and claim.value == "2022-03-15"
    claim = extract_claims("The cap is $5,000 per claim.")[0]
    assert claim.value == "5000" and claim.unit == "$"
