"""Types for claim-level answer verification (experimental, shadow mode only).

A verdict here is advisory. Nothing in this package changes an answer, a
citation or an abstention; it only describes how well each atomic claim of a
finished answer is backed by the evidence that answer cited.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any


class ClaimKind(StrEnum):
    NUMBER = "number"
    DATE = "date"
    PARTY = "party"
    RELATIONSHIP = "relationship"
    NEGATION = "negation"
    CONDITION = "condition"
    EXCEPTION = "exception"
    GOVERNING_LAW = "governing_law"
    OTHER = "other"


class Provenance(StrEnum):
    """How the claim's value relates to the evidence it cites."""

    EXTRACTED = "extracted"  # written in the evidence as the claim writes it
    NORMALIZED = "normalized"  # the same value written differently (1,000 / 1000; two date formats)
    INFERRED = "inferred"  # follows from the evidence but is not written there
    COMPUTED = "computed"  # produced by a recorded operation over recorded operands


class Verdict(StrEnum):
    SUPPORTED = "SUPPORTED"
    CONTRADICTED = "CONTRADICTED"
    INSUFFICIENT = "INSUFFICIENT"
    NOT_APPLICABLE = "NOT_APPLICABLE"  # abstentions and boilerplate: nothing to verify


class Method(StrEnum):
    DETERMINISTIC = "deterministic"
    SEMANTIC = "semantic"


class Rollup(StrEnum):
    FLAGGED = "flagged"  # at least one claim is contradicted
    UNVERIFIED = "unverified"  # nothing contradicted, but not every claim is supported
    VERIFIED = "verified"  # every claim is supported
    NOT_APPLICABLE = "not_applicable"  # an abstention: no claims to verify


@dataclass(frozen=True)
class EvidenceItem:
    """One authorized passage: citation identity (document + chunk id) and text."""

    label: str  # the citation tag exactly as it appears in the answer
    chunk_id: str
    document: str
    text: str


@dataclass(frozen=True)
class Claim:
    text: str  # the atomic claim, citation tags removed
    kind: ClaimKind = ClaimKind.OTHER
    entity: str | None = None
    attribute: str | None = None
    value: str | None = None
    unit: str | None = None  # currency code, "%", or a unit word
    value_provenance: Provenance = Provenance.EXTRACTED
    citation_labels: tuple[str, ...] = ()  # tags written in the claim's own sentence
    index: int = 0
    # Where the labels come from: the claim's own sentence, its paragraph/bullet, or the whole answer.
    citation_scope: str = "sentence"
    calculation: dict[str, Any] | None = None  # recorded E3 operation, for computed claims

    @property
    def inherited_citations(self) -> bool:
        return self.citation_scope != "sentence"

    def with_provenance(self, provenance: Provenance) -> "Claim":
        return replace(self, value_provenance=provenance)


@dataclass(frozen=True)
class ClaimVerification:
    claim: Claim
    citations: tuple[str, ...]  # citation labels the verdict was checked against
    verdict: Verdict
    reason: str
    method: Method = Method.DETERMINISTIC
    evidence_text: str | None = None  # the supporting or conflicting passage excerpt
    calculation: dict[str, Any] | None = None
    elapsed_ms: float = 0.0

    def to_record(self) -> dict[str, Any]:
        return {
            "index": self.claim.index,
            "claim": self.claim.text,
            "kind": self.claim.kind.value,
            "entity": self.claim.entity,
            "attribute": self.claim.attribute,
            "value": self.claim.value,
            "unit": self.claim.unit,
            "provenance": self.claim.value_provenance.value,
            "citations": list(self.citations),
            "verdict": self.verdict.value,
            "reason": self.reason,
            "method": self.method.value,
            "evidence_text": self.evidence_text,
            "calculation": self.calculation,
            "elapsed_ms": round(self.elapsed_ms, 2),
        }


@dataclass(frozen=True)
class AnswerVerification:
    claims: tuple[ClaimVerification, ...] = ()
    abstained: bool = False
    elapsed_ms: float = 0.0
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def rollup(self) -> Rollup:
        """Any CONTRADICTED -> flagged; every claim SUPPORTED -> verified; an
        abstention (or nothing to verify) -> not applicable; otherwise unverified."""
        checked = [c for c in self.claims if c.verdict is not Verdict.NOT_APPLICABLE]
        if self.abstained or not checked:
            return Rollup.NOT_APPLICABLE
        if any(c.verdict is Verdict.CONTRADICTED for c in checked):
            return Rollup.FLAGGED
        if all(c.verdict is Verdict.SUPPORTED for c in checked):
            return Rollup.VERIFIED
        return Rollup.UNVERIFIED

    def to_record(self) -> dict[str, Any]:
        return {
            "rollup": self.rollup.value,
            "abstained": self.abstained,
            "elapsed_ms": round(self.elapsed_ms, 2),
            "notes": list(self.notes),
            "claims": [c.to_record() for c in self.claims],
        }
