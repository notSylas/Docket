"""Mechanical screen of recorded real-model answers against the exposed development key. It checks value, status and citation
only; the strict grade (units, period, entity, claims) is the recorded manual one in grades.json. Never calls a model."""
import hashlib, json, pathlib, re

ANSWERED = {"complete", "complete_answer", "answered", "complete_with_citations", "supported"}


def screen(row: dict, key: dict) -> dict:
    answer = (row.get("answer") or "").replace("**", "")
    flat = answer.replace(",", "").casefold()
    values = [str(v).replace(",", "").casefold() for v in [*(key.get("accepted_equivalents") or []), key.get("expected_value")] if v]
    number = str(key.get("expected_value") or "").replace(",", "")
    value_ok = any(v in flat for v in values) or bool(number and re.search(rf"(?<![\d.]){re.escape(number)}(?![\d])", flat))
    cited = {str(c) for c in row.get("citations") or []}
    return {"status_ok": str(row.get("status")) in ANSWERED, "value_present": value_ok,
            "supporting_cited": bool(cited & set(key.get("supporting_documents") or [])),
            "all_cited_supporting": cited <= set(key.get("supporting_documents") or [])}


def rows(path: pathlib.Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()]


def recorded_evidence(row: dict, grade: dict | None, recorded_commit: str | None, head: str) -> tuple[str, str]:
    """What a saved answer says about the candidate `head`. A grade counts only for the exact answer bytes it was given
    for, and a recording made by other code is history, not regression evidence."""
    if grade is None:
        return "BLOCKED", f"recorded, not yet strictly graded: {row.get('answer')!s:.200}"
    if grade.get("answer_sha256") != hashlib.sha256((row.get("answer") or "").encode()).hexdigest():
        return "BLOCKED", "the recorded grade is not bound to this answer's bytes"
    said = f"{grade['grade']}: {grade['why']}"
    if recorded_commit != head:
        return "SKIP", f"historical ({str(recorded_commit)[:12]}), says nothing about this candidate; then {said}"
    return ("PASS" if grade["grade"] == "strict_correct" else "FAIL"), said
