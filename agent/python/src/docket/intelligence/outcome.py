"""INT-05: the one closed vocabulary for how a question ended, and the one place that maps the engine's codes onto it.

Everything that produces or interprets an answer outcome (the table path, the prose path, refusals, authorization
failures, cancellation, infrastructure failures, clarification) goes through `classify` / `for_error`; the worker
returns the value as ``answer_outcome``, the daemon passes it through unchanged and the evaluation code reads it with
`is_answered`. Only ``complete`` means "the question was answered and every check that applies passed".
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Any


class AnswerOutcome(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    CLARIFICATION_REQUIRED = "clarification_required"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    UNSUPPORTED_OPERATION = "unsupported_operation"
    AUTHORIZATION_FAILURE = "authorization_failure"
    CANCELLED = "cancelled"
    INFRASTRUCTURE_FAILURE = "infrastructure_failure"


OUTCOMES = frozenset(o.value for o in AnswerOutcome)
# An answer was given (possibly qualified). Every other outcome is a refusal, a question back, or a failure.
ANSWERED = frozenset({AnswerOutcome.COMPLETE, AnswerOutcome.PARTIAL})
# Terminal failures: no other route may paper over them, and none is ever reported as a success.
NO_FALLBACK = frozenset({AnswerOutcome.CANCELLED, AnswerOutcome.INFRASTRUCTURE_FAILURE, AnswerOutcome.AUTHORIZATION_FAILURE})

_AMBIGUOUS = frozenset({"ambiguous_column", "ambiguous_row", "ambiguous_table", "ambiguous_entity"})
_UNSUPPORTED = frozenset({"unsupported", "incompatible_units", "too_large"})


def is_answered(value: str | AnswerOutcome | None) -> bool:
    return value in {o.value for o in ANSWERED}


def allows_fallback(value: str | AnswerOutcome) -> bool:
    """Whether another route may try the question after this outcome (never after a terminal failure)."""
    return value not in {o.value for o in NO_FALLBACK}


def for_error(exc: BaseException | str | None) -> AnswerOutcome:
    """A question that raised (or was stopped) instead of ending: cancellation or an infrastructure failure, never a success."""
    name = exc if isinstance(exc, str) else type(exc).__name__
    return AnswerOutcome.CANCELLED if "cancel" in (name or "").casefold() else AnswerOutcome.INFRASTRUCTURE_FAILURE


def _value(x: Any) -> Any:
    return getattr(x, "value", x)


def classify(result: Any) -> AnswerOutcome:
    """The outcome of a `QueryResult`-like object (read with getattr: older records and test doubles lack fields)."""
    checks = getattr(result, "answer_checks", None) or {}
    table = getattr(result, "table_query", None) or {}
    refusal = (table.get("refusal") or {}).get("code")
    reason = _value(getattr(result, "abstention_reason", None))
    if checks.get("unauthorized"):
        return AnswerOutcome.AUTHORIZATION_FAILURE
    if getattr(result, "abstained", False):
        if reason == "PERMISSION_CHANGED" or refusal == "unauthorized":
            return AnswerOutcome.AUTHORIZATION_FAILURE
        if reason == "VERIFIER_UNAVAILABLE":
            return AnswerOutcome.INFRASTRUCTURE_FAILURE
        if getattr(result, "ambiguity", None) or refusal in _AMBIGUOUS:
            return AnswerOutcome.CLARIFICATION_REQUIRED
        if refusal in _UNSUPPORTED or reason == "INVALID_DERIVATION":
            return AnswerOutcome.UNSUPPORTED_OPERATION
        return AnswerOutcome.INSUFFICIENT_EVIDENCE
    if getattr(result, "ambiguity", None):
        return AnswerOutcome.CLARIFICATION_REQUIRED
    from docket.intelligence.query.table_rows import is_guard_answer

    if is_guard_answer(getattr(result, "answer", None)):
        # The named-row guard's own reply ("I could not give a reliable answer from this table. This is the row as read ...")
        # quotes a stored row; it does not answer the question, so it is never a complete (or partial) answer.
        return AnswerOutcome.INSUFFICIENT_EVIDENCE
    if table.get("status") == "answered":
        status = table.get("answer_status")
        if status == "insufficient_evidence":
            return AnswerOutcome.INSUFFICIENT_EVIDENCE
        if status == "partial" or any(not r.get("satisfied", True) for r in table.get("requirements") or []):
            return AnswerOutcome.PARTIAL
    elif table.get("status") in ("fallback", "limitation") and (table.get("contract") or {}).get("numeric"):
        # a requested calculation that the table engine did not perform; whatever text answered it is not a calculation,
        # unless the audit independently recomputed every figure it states from operands printed in the cited passages
        # (`checked.derivations`, no violation): then the calculation was performed and verified, by the verifier.
        checked = checks.get("checked") or {}
        contract = table.get("contract") or {}
        if (contract.get("prose_only") or contract.get("misrouted")) and _quoted_from_prose(result, checked, checks):
            # No offered table is about the question and no calculation was asked: a figure the passages print, quoted
            # with its citation, is a looked-up answer, not an unperformed calculation.
            pass
        elif not (checked.get("derivations") and checked.get("numeric_support") is True and not checks.get("violations")):
            return AnswerOutcome.PARTIAL
    completeness = getattr(result, "completeness", None)
    if isinstance(completeness, dict) and completeness.get("status") in ("incomplete", "unverified"):
        return AnswerOutcome.PARTIAL
    if checks.get("violations"):
        return AnswerOutcome.PARTIAL
    return AnswerOutcome.COMPLETE


def _quoted_from_prose(result: Any, checked: dict, checks: dict) -> bool:
    from docket.intelligence.query.unified import asks_for_computed_figure

    question = getattr(result, "question", "") or ""
    answer = re.sub(r"\[[^\]]*\]", " ", getattr(result, "answer", "") or "")
    return (not asks_for_computed_figure(question) and bool(getattr(result, "citations", None))
            and checked.get("numeric_support") is True and not checks.get("violations") and bool(re.search(r"\d", answer)))


def requirement_kinds(result: Any) -> list[str]:
    """Closed kinds of the table requirements that were not satisfied (no free text leaves the worker)."""
    table = getattr(result, "table_query", None) or {}
    kinds = [r["kind"] for r in table.get("requirements") or [] if not r.get("satisfied", True) and isinstance(r.get("kind"), str)]
    return sorted(set(kinds))
