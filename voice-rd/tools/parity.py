"""Voice-vs-text parity contract (prototype, isolated). The voice path may only change HOW a request arrives (STT) and HOW the
verified answer is rendered (normalized speech). It must reach the SAME authorized pipeline and produce the SAME structured
result. `Result` is the minimal projection of a pipeline result that parity is judged on.

Gates (all must hold; any failure => the voice turn must NOT be spoken as an answer):
  G1 intent        same intent label
  G2 entities      same set of named entities (documents, parties, accounts) after canonicalisation
  G3 periods       same resolved periods (ISO dates / fiscal years)
  G4 operands      same operands with same units and values (Decimal-exact)
  G5 calculation   same operation and same result; a voice result computed from unverified operands is never 'verified'
  G6 citations     same citation set (doc id + locator); none dropped, none invented
  G7 abstention    abstained-in-text  <=>  abstained-in-voice (never turns an abstention into an answer)
  G8 negation      polarity of every claim preserved
  G9 spoken text   verify(source_answer, spoken, ledger) has no issues (speech_norm), i.e. every number round-trips
  G10 authz        identical authorization scope; voice never widens it
"""
from __future__ import annotations
from dataclasses import dataclass, field
from decimal import Decimal


@dataclass
class Result:
    intent: str
    entities: frozenset = frozenset()
    periods: frozenset = frozenset()
    operands: tuple = ()            # ((name, Decimal value, unit), ...)
    calc: tuple | None = None       # (operation, Decimal result, unit)
    citations: frozenset = frozenset()   # {(doc_id, locator)}
    abstained: bool = False
    claims: tuple = ()              # ((claim_id, polarity: bool), ...)
    authz_scope: frozenset = frozenset()
    verified: bool = False
    spoken_issues: tuple = ()


def parity(text: Result, voice: Result) -> list[str]:
    f = []
    if text.intent != voice.intent: f.append(f"G1 intent {text.intent!r} != {voice.intent!r}")
    if text.entities != voice.entities: f.append(f"G2 entities differ: {sorted(text.entities ^ voice.entities)}")
    if text.periods != voice.periods: f.append(f"G3 periods differ: {sorted(text.periods ^ voice.periods)}")
    if sorted(text.operands) != sorted(voice.operands): f.append("G4 operands differ")
    if text.calc != voice.calc: f.append(f"G5 calculation differs: {text.calc} vs {voice.calc}")
    if voice.calc and not voice.verified: f.append("G5 voice presents an unverified calculation")
    if text.citations != voice.citations: f.append(f"G6 citations differ: {sorted(text.citations ^ voice.citations)}")
    if text.abstained != voice.abstained: f.append("G7 abstention differs")
    if sorted(text.claims) != sorted(voice.claims): f.append("G8 claim polarity differs")
    if voice.spoken_issues: f.append(f"G9 spoken-text issues: {list(voice.spoken_issues)}")
    if text.authz_scope != voice.authz_scope: f.append("G10 authorization scope differs")
    return f
