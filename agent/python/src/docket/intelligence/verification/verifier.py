"""Verify a finished answer claim by claim: deterministic checks first, the
optional semantic verifier second. Never raises on bad input, never edits the
answer."""

from __future__ import annotations

import time
from collections.abc import Sequence

from docket.intelligence.verification import checks
from docket.intelligence.verification.checks import Finding
from docket.intelligence.verification.extraction import extract_claims
from docket.intelligence.verification.models import (
    AnswerVerification,
    Claim,
    ClaimVerification,
    EvidenceItem,
    Method,
    Provenance,
    Verdict,
)
from docket.intelligence.verification.semantic import SemanticResult, SemanticVerifier

_BOILERPLATE = ("computed by docket", "not verified (", "column headings:", "only the first passages")
_MAX_SEMANTIC_CLAIMS = 8


class _Budget:
    """Caps the number of semantic calls per answer; past it a claim stays unverified."""

    def __init__(self, inner: SemanticVerifier | None, limit: int):
        self._inner, self._left, self.skipped = inner, limit, False

    def verify(self, claim: Claim, evidence: Sequence[EvidenceItem]) -> SemanticResult:
        if self._left <= 0 or self._inner is None:
            self.skipped = True
            return SemanticResult(Verdict.INSUFFICIENT, reason="semantic check budget used up")
        self._left -= 1
        return self._inner.verify(claim, evidence)


def _is_boilerplate(claim: Claim) -> bool:
    low = claim.text.lower()
    return claim.calculation is not None and any(low.startswith(p) or p in low[:40] for p in _BOILERPLATE)


def _deterministic(
    claim: Claim, cited: list[EvidenceItem], authorized: Sequence[EvidenceItem]
) -> tuple[Finding | None, list[Finding]]:
    """The deciding finding (CONTRADICTED or SUPPORTED) if any, and the rest."""
    notes: list[Finding] = []
    runners = [lambda: checks.check_source(claim, cited, authorized)]
    if claim.calculation is not None:
        runners.append(lambda: checks.check_calculation(claim, claim.calculation or {}))
    elif claim.citation_scope != "answer" and cited:
        runners += [
            lambda: checks.check_governing_law(claim, cited),
            lambda: checks.check_dates(claim, cited),
            lambda: checks.check_numbers(claim, cited),
            lambda: checks.check_parties(claim, cited),
        ]
    for run in runners:
        finding = run()
        if finding is None:
            continue
        if finding.verdict is Verdict.CONTRADICTED:
            return finding, notes
        notes.append(finding)
    if claim.calculation is None and cited and claim.citation_scope != "answer":
        quote = checks.check_verbatim(claim, cited)
        if quote is not None and not any(n.blocking for n in notes):
            return quote, notes
    for n in notes:
        if n.verdict is Verdict.SUPPORTED:
            return n, notes
    return None, notes


def verify_claim(
    claim: Claim, authorized: Sequence[EvidenceItem], semantic: SemanticVerifier | None = None
) -> ClaimVerification:
    start = time.perf_counter()
    by_label = {e.label: e for e in authorized}
    cited = [by_label[label] for label in claim.citation_labels if label in by_label]

    def done(verdict: Verdict, reason: str, *, method: Method = Method.DETERMINISTIC, claim_: Claim | None = None,
             evidence_text: str | None = None) -> ClaimVerification:
        return ClaimVerification(
            claim=claim_ or claim, citations=tuple(e.label for e in cited), verdict=verdict, reason=reason,
            method=method, evidence_text=evidence_text, calculation=claim.calculation,
            elapsed_ms=(time.perf_counter() - start) * 1000,
        )

    if _is_boilerplate(claim):
        return done(Verdict.NOT_APPLICABLE, "generated boilerplate, not a factual claim")
    decided, notes = _deterministic(claim, cited, authorized)
    provenance = next((n.provenance for n in notes if n.provenance), None)
    shaped = claim.with_provenance(provenance) if provenance else claim
    if decided is not None:
        final = claim.with_provenance(decided.provenance) if decided.provenance else shaped
        return done(decided.verdict, decided.reason, claim_=final, evidence_text=decided.evidence_text)
    blocking = next((n for n in notes if n.blocking), None)
    base_reason = (
        blocking.reason if blocking else notes[0].reason if notes else
        "no citation of its own" if not cited else "no deterministic check applies"
    )
    if not cited:
        return done(Verdict.INSUFFICIENT, "the claim cites no passage of the authorized evidence")
    if semantic is None:
        return done(Verdict.INSUFFICIENT, base_reason, claim_=shaped)
    result = semantic.verify(claim, cited)
    if result.verdict is Verdict.SUPPORTED and blocking is not None:
        return done(Verdict.INSUFFICIENT, f"semantic SUPPORTED not accepted: {blocking.reason}", claim_=shaped)
    final = shaped
    if result.verdict is Verdict.SUPPORTED and not any(n.grounded for n in notes):
        final = shaped.with_provenance(Provenance.INFERRED)  # nothing literal to match: the model's reading
    out = done(result.verdict, result.reason or base_reason, method=Method.SEMANTIC, claim_=final,
               evidence_text=result.supporting_quote or None)
    return out


def verify_answer(
    answer: str,
    authorized: Sequence[EvidenceItem],
    *,
    abstained: bool = False,
    calculation: dict | None = None,
    semantic: SemanticVerifier | None = None,
) -> AnswerVerification:
    """Per-claim verdicts and the answer-level roll-up for ``answer``.
    ``authorized`` is every passage the answer was allowed to cite."""
    start = time.perf_counter()
    if abstained:
        return AnswerVerification(abstained=True)
    claims = extract_claims(answer, calculation=calculation if (calculation or {}).get("status") == "answered" else None)
    notes: list[str] = []
    out: list[ClaimVerification] = []
    budget = _Budget(semantic, _MAX_SEMANTIC_CLAIMS)
    for claim in claims:
        out.append(verify_claim(claim, authorized, budget if semantic is not None else None))
    if budget.skipped:
        notes.append(f"semantic check limited to the first {_MAX_SEMANTIC_CLAIMS} claims")
    return AnswerVerification(
        claims=tuple(out), abstained=False, elapsed_ms=(time.perf_counter() - start) * 1000, notes=tuple(notes)
    )
