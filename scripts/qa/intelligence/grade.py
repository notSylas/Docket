"""Mechanical screen of recorded real-model answers against the exposed development key. It checks value, status and citation
only; the strict grade (units, period, entity, claims) is the recorded manual one in grades.json. Never calls a model."""
import json, pathlib, re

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
