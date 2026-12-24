"""Deterministic claim checks: positives (flagged) and "must not flag" negatives."""

from __future__ import annotations

from docket.intelligence.verification.checks import (
    check_dates,
    check_governing_law,
    check_numbers,
    check_parties,
    check_source,
    check_verbatim,
)
from docket.intelligence.verification.models import Claim, EvidenceItem, Provenance, Verdict

L1 = "[Contract.pdf #chk_11111111]"
L2 = "[Other.pdf #chk_22222222]"


def ev(text: str, label: str = L1, doc: str = "Contract.pdf") -> EvidenceItem:
    return EvidenceItem(label, label.split("#")[1].rstrip("]"), doc, text)


def claim(text: str, labels=(L1,)) -> Claim:
    return Claim(text=text, citation_labels=tuple(labels))


NOTICE = ev("The Customer must provide at least sixty (60) days prior written notice to terminate this Agreement.")


def codes(finding):
    return None if finding is None else finding.verdict


# ---- numbers -------------------------------------------------------------

def test_numeric_mismatch_flagged():
    f = check_numbers(claim("The customer must give ninety (90) days written notice to terminate."), [NOTICE])
    assert f.verdict is Verdict.CONTRADICTED and "60" in f.reason


def test_numeric_match_with_words_and_digits_not_flagged():
    f = check_numbers(claim("Termination requires sixty days of written notice."), [NOTICE])
    assert f.verdict is Verdict.INSUFFICIENT and f.grounded
    f = check_numbers(claim("Termination requires 60 days written notice."), [NOTICE])
    assert f.grounded


def test_number_formatting_comma_and_dollar_vs_code():
    e = ev("The Licensee shall pay a fee of USD 1,000 annually.")
    f = check_numbers(claim("The licensee pays $1000 annually as a fee."), [e])
    assert f.grounded and f.verdict is Verdict.INSUFFICIENT
    assert check_numbers(claim("The annual fee is $1,000."), [e]).grounded


def test_unrelated_number_is_insufficient_not_contradicted():
    f = check_numbers(claim("The agreement has 12 exhibits attached."), [NOTICE])
    assert f.verdict is Verdict.INSUFFICIENT and f.blocking


def test_ambiguous_conflicting_figures_not_flagged():
    e = ev("Notice of sixty (60) days is required for convenience; notice of thirty (30) days is required for cause.")
    f = check_numbers(claim("Notice of ninety (90) days is required."), [e])
    assert f.verdict is Verdict.INSUFFICIENT and f.blocking
    # a clearly better-bound figure wins even when another figure is present
    e2 = ev("Termination for convenience needs sixty (60) days written notice. Cure periods last thirty (30) days.")
    f = check_numbers(claim("Termination for convenience needs ninety (90) days written notice."), [e2])
    assert f.verdict is Verdict.CONTRADICTED and "60" in f.reason


def test_currency_mismatch_flagged_and_dollar_family_not():
    e = ev("The cap on liability is GBP 5,000 per claim.")
    f = check_numbers(claim("The cap on liability is $5,000 per claim."), [e])
    assert f.verdict is Verdict.CONTRADICTED and "unit" in f.reason
    e2 = ev("The cap on liability is USD 5,000 per claim.")
    assert check_numbers(claim("The cap on liability is $5,000 per claim."), [e2]).verdict is Verdict.INSUFFICIENT


def test_percent_vs_absolute_flagged():
    e = ev("The late payment charge is $5 per invoice.")
    f = check_numbers(claim("The late payment charge is 5% per invoice."), [e])
    assert f.verdict is Verdict.CONTRADICTED


def test_scale_mismatch_flagged():
    e = ev("The aggregate liability cap is $5,000 for all claims.")
    f = check_numbers(claim("The aggregate liability cap is $5 million for all claims."), [e])
    assert f.verdict is Verdict.CONTRADICTED


def test_section_numbers_and_identifiers_are_not_quantities():
    f = check_numbers(claim("Under Article 14.1 of order SO-4037 the law applies."), [NOTICE])
    assert f is None


# ---- dates ---------------------------------------------------------------

DATE_EV = ev("This Agreement is made and effective as of July 15, 2005 between the parties.")


def test_date_mismatch_flagged():
    f = check_dates(claim("The agreement is effective on August 1, 2005."), [DATE_EV])
    assert f.verdict is Verdict.CONTRADICTED and "2005-07-15" in f.reason


def test_date_formats_normalized_not_flagged():
    for text in ("The effective date is 15 July 2005.", "It took effect on 2005-07-15.", "Effective 07/15/2005."):
        f = check_dates(claim(text), [DATE_EV])
        assert f.verdict is Verdict.INSUFFICIENT and f.grounded, text
    assert check_dates(claim("Effective 15th day of July, 2005."), [DATE_EV]).provenance is Provenance.NORMALIZED


def test_date_with_different_event_not_flagged():
    f = check_dates(claim("The agreement expires on August 1, 2008."), [DATE_EV])
    assert f.verdict is Verdict.INSUFFICIENT and f.blocking


# ---- governing law -------------------------------------------------------

LAW = ev("This Agreement shall be governed by and construed in accordance with the laws of the State of New York, without regard to conflicts.")


def test_governing_law_swap_flagged():
    f = check_governing_law(claim("The agreement is governed by the laws of the State of Texas."), [LAW])
    assert f.verdict is Verdict.CONTRADICTED and "texas" in f.reason


def test_governing_law_match_not_flagged_with_or_without_state_prefix():
    for text in ("It is governed by New York law.", "It is governed by the laws of New York."):
        assert check_governing_law(claim(text), [LAW]).verdict is Verdict.INSUFFICIENT
    assert check_governing_law(claim("It is governed by the laws of the State of New York."), [LAW]).grounded


def test_incorporation_statement_is_not_a_governing_law_clause():
    e = ev("Company is a corporation organized under the laws of the State of Delaware.")
    f = check_governing_law(claim("The agreement is governed by the laws of the State of Delaware."), [e])
    assert f.verdict is Verdict.INSUFFICIENT and f.blocking


# ---- parties -------------------------------------------------------------

PARTY = ev('This Agreement is made between Skype Communications, S.A. ("Skype") and Tom Online Inc. (the "Licensee").')


def test_wrong_party_flagged_only_when_unambiguous():
    f = check_parties(claim("The counterparty to the licensee is Acme Widgets Corp."), [PARTY])
    assert f.verdict is Verdict.CONTRADICTED and "Acme" in f.reason
    assert check_parties(claim("The agreement is between Tom Online Inc. and Skype Communications, S.A."), [PARTY]).grounded


def test_party_absent_without_other_names_is_insufficient():
    e = ev("The term is three years from the start.")
    f = check_parties(claim("The counterparty is Acme Widgets Corp."), [e])
    assert f.verdict is Verdict.INSUFFICIENT


def test_party_known_via_document_name():
    e = ev("The term is three years.", doc="Acme Widgets Corp Agreement.pdf")
    assert check_parties(claim("The counterparty is Acme Widgets Corp."), [e]).grounded


# ---- sources -------------------------------------------------------------

def test_unknown_citation_flagged():
    c = claim("The fee is $5.", labels=("[Ghost.pdf #chk_99999999]",))
    f = check_source(c, [], [NOTICE])
    assert f.verdict is Verdict.CONTRADICTED


def test_named_document_differs_from_cited_document():
    other = ev("Fee schedule text.", label=L2, doc="Other.pdf")
    f = check_source(claim("According to Other.pdf the fee is $5."), [NOTICE], [NOTICE, other])
    assert f.verdict is Verdict.CONTRADICTED
    assert check_source(claim("According to Contract.pdf the fee is $5."), [NOTICE], [NOTICE, other]) is None


def test_inherited_answer_scope_never_source_flags():
    c = Claim(text="Something.", citation_labels=("[Ghost.pdf #chk_99999999]",), citation_scope="answer")
    assert check_source(c, [], [NOTICE]) is None


# ---- verbatim quotes -----------------------------------------------------

def test_verbatim_quote_supported_with_elision_and_curly_quotes():
    e = ev("ABG is the only person or entity that can authorize the use of Shaq Rights on or in connection with any product.")
    f = check_verbatim(claim("“ABG is the only person or entity ... can authorize the use of Shaq Rights”"), [e])
    assert f.verdict is Verdict.SUPPORTED
    assert check_verbatim(claim('"ABG is the only person or entity that can revoke the use of Shaq Rights"'), [e]) is None
