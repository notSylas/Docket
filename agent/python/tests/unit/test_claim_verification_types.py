"""Claim-verification types: verdict roll-up and records."""

from __future__ import annotations

from docket.intelligence.verification.models import (
    AnswerVerification,
    Claim,
    ClaimKind,
    ClaimVerification,
    Method,
    Provenance,
    Rollup,
    Verdict,
)


def _cv(verdict: Verdict, text: str = "A claim here.") -> ClaimVerification:
    return ClaimVerification(Claim(text=text), ("[a.pdf #chk_1]",), verdict, "why", Method.DETERMINISTIC)


def test_rollup_any_contradicted_is_flagged():
    a = AnswerVerification((_cv(Verdict.SUPPORTED), _cv(Verdict.CONTRADICTED), _cv(Verdict.INSUFFICIENT)))
    assert a.rollup is Rollup.FLAGGED


def test_rollup_insufficient_only_is_unverified():
    assert AnswerVerification((_cv(Verdict.SUPPORTED), _cv(Verdict.INSUFFICIENT))).rollup is Rollup.UNVERIFIED
    assert AnswerVerification((_cv(Verdict.INSUFFICIENT),)).rollup is Rollup.UNVERIFIED


def test_rollup_all_supported_is_verified_and_not_applicable_is_ignored():
    a = AnswerVerification((_cv(Verdict.SUPPORTED), _cv(Verdict.NOT_APPLICABLE), _cv(Verdict.SUPPORTED)))
    assert a.rollup is Rollup.VERIFIED


def test_abstention_and_empty_are_not_applicable():
    assert AnswerVerification(abstained=True).rollup is Rollup.NOT_APPLICABLE
    assert AnswerVerification(()).rollup is Rollup.NOT_APPLICABLE
    assert AnswerVerification((_cv(Verdict.NOT_APPLICABLE),)).rollup is Rollup.NOT_APPLICABLE


def test_record_keeps_provenance_and_method_separate():
    claim = Claim(text="Sum is 5.", kind=ClaimKind.NUMBER, value="5", value_provenance=Provenance.COMPUTED)
    record = ClaimVerification(claim, (), Verdict.SUPPORTED, "r", Method.SEMANTIC).to_record()
    assert record["provenance"] == "computed" and record["method"] == "semantic"
    assert record["verdict"] == "SUPPORTED" and record["kind"] == "number"
    assert AnswerVerification((_cv(Verdict.SUPPORTED),)).to_record()["rollup"] == "verified"


def test_claim_scope_flag():
    assert not Claim(text="x").inherited_citations
    assert Claim(text="x", citation_scope="block").inherited_citations
