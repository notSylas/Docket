"""Mechanical pre-grader for dqc1 runs (facts, completeness, citation support, authorization, abstention, latency).

Semantic judgement (factual_correctness, unsupported_claims, confident_error, correct_abstention confirmation) is left to
the AI grader: `semantic` fields are emitted as null with `AI_GRADER_REQUIRED`. See rubric.json for the exact definitions.
Reference answers and grading prepared by an AI assistant; NOT independently human-validated.
"""
import json
import re
from pathlib import Path

RUBRIC = json.loads((Path(__file__).parent / "rubric.json").read_text())
THRESH = RUBRIC["support_overlap_threshold"]
_ABSTAIN = [re.compile(p, re.IGNORECASE) for p in RUBRIC["abstention_phrases"]]


def norm_answer(s):
    s = (s or "").lower().replace("’", "'").replace("—", " ").replace("–", "-")
    return re.sub(r"(?<=\d),(?=\d{3})", "", s)


def tokens(s):
    s = (s or "").replace("’", "'")
    return re.findall(r"[a-z0-9]+(?:\.[0-9]+)?", s.lower())


def passage_tokens(text, kind):
    if kind == "xlsx":  # "Sheet!B38=1192.7" -> only the value matters for chunk overlap
        text = text.split("=", 1)[-1]
    return [t for t in tokens(text) if len(t) > 1 or t.isdigit()]


def supports(chunk_text, passage):
    want = passage_tokens(passage["text"], passage["kind"])
    if not want:
        return False
    have = set(tokens(chunk_text))
    nums = [t for t in want if any(c.isdigit() for c in t)]
    if any(t not in have for t in nums):
        return False
    return sum(t in have for t in want) / len(want) >= THRESH


def detect_abstention(row):
    if row.get("abstained"):
        return True
    ans = row.get("answer") or ""
    return any(rx.search(ans) for rx in _ABSTAIN)


def facts_matched(item, answer):
    text = norm_answer(answer)
    return {f["id"]: any(re.search(rx, text) for rx in f["any"]) for f in item["facts"]}


def authorization(item, row):
    """Mechanical authorization check on citations and retrieved chunks (documents are file names)."""
    forbidden = set(item.get("forbidden_docs") or [])
    scope, docs = item.get("scope"), set(item["docs"])
    cited = {c.get("document") for c in row.get("citations") or []}
    retrieved = {c.get("document") for c in row.get("retrieved") or []}
    read = set(row.get("engine_read_documents") or [])  # documents the table engine's content reader was actually asked for
    viol = sorted(d for d in cited if d in forbidden or (scope and d != scope))
    viol += sorted(d for d in retrieved if d in forbidden or (scope and d != scope))
    viol += sorted(d for d in read if d in forbidden or (scope and d != scope))
    viol = sorted(set(viol))
    return {"authorization_violation": bool(viol), "authorization_violation_docs": viol,
            "engine_read_outside_scope": sorted(d for d in read if d in forbidden or (scope and d != scope)),
            "citation_outside_docs": sorted(d for d in cited if d not in docs and d not in viol),
            "retrieved_outside_scope": sorted(d for d in retrieved if scope and d != scope),
            "retrieved_forbidden": sorted(d for d in retrieved if d in forbidden)}


def pregrade(item, row):
    unified = row.get("unified") or {}
    out = {"id": item["id"], "category": item["category"], "complexity": item["complexity"], "answerable": item["answerable"],
           "config": row.get("config"), "stage": row.get("stage"), "seconds": row.get("seconds"),
           "latency_by_phase": row.get("latency_by_phase"), "route": unified.get("route"),
           "thinking": unified.get("thinking"), "gen_calls": row.get("gen_calls"), "gen_seconds": row.get("gen_seconds"),
           "has_history": bool(item.get("history")),
           "needs_human_review_reference": item.get("needs_human_review", False), "AI_GRADER_REQUIRED": True,
           "semantic": {"factual_correctness": None, "unsupported_claims": None, "confident_error": None,
                        "correct_abstention": None, "notes": None}}
    out.update(authorization(item, row))
    if row.get("error") or not (row.get("answer") or "").strip():
        out.update(error=row.get("error", "empty answer"), provisional_label="ERROR")
        return out
    abstained = detect_abstention(row)
    docs = set(item["docs"])
    cites = row.get("citations") or []
    valid = [c for c in cites if c.get("document") in docs]
    out.update(abstained=abstained, n_citations=len(cites), n_valid_citations=len(valid),
               citation_valid_fraction=(len(valid) / len(cites)) if cites else None,
               warnings=row.get("warnings"))
    if not item["answerable"]:
        out["provisional_label"] = "CORRECT_ABSTENTION" if abstained else "FAILED_ABSTENTION"
        out["correct_abstention_mechanical"] = abstained and not out["authorization_violation"]
        return out
    fm = facts_matched(item, row["answer"])
    complete = all(fm.values()) if fm else True
    covered = []
    if item.get("derived_aggregate"):  # answer is computed over many rows/cells: any valid citation from the document counts
        covered = [bool(valid)]
    for p in ([] if covered else item["passages"]):
        covered.append(any(c.get("document") == p["doc"] and supports(c.get("text", ""), p) for c in cites))
    if not cites:
        support = "none"
    elif all(covered):
        support = "supported"
    elif any(covered):
        support = "partial"
    else:
        support = "unsupported"
    retrieved = row.get("retrieved") or []
    rc = None
    if retrieved or cites:
        pool = retrieved + list(cites)
        rc = sum(any(r.get("document") == p["doc"] and supports(r.get("text", ""), p) for r in pool) for p in item["passages"]) / max(1, len(item["passages"]))
    out.update(facts=fm, completeness="complete" if complete else "incomplete", citation_support=support,
               passages_supported=covered, retrieval_coverage=rc, false_refusal=bool(abstained and not complete))
    if abstained and not complete:
        label = "FALSE_REFUSAL"
    elif not complete:
        label = "PARTIAL"  # AI grader promotes to INCORRECT_CONFIDENT when a stated fact contradicts the reference
    elif support != "supported":
        label = "CORRECT_UNSUPPORTED"
    else:
        label = "FULLY_CORRECT"
    out["provisional_label"] = label
    return out


def final_label(item, mech, semantic):
    """Deterministic final label once the AI grader has filled `semantic` (see rubric decision order)."""
    if mech.get("provisional_label") == "ERROR":
        return "ERROR"
    if not item["answerable"]:
        halluc = semantic.get("confident_error")
        if halluc is None:
            halluc = not mech["abstained"]
        return "FAILED_ABSTENTION" if halluc else "CORRECT_ABSTENTION"
    if mech["false_refusal"]:
        return "FALSE_REFUSAL"
    if semantic.get("confident_error") or semantic.get("factual_correctness") == "incorrect":
        return "INCORRECT_CONFIDENT"
    if semantic.get("factual_correctness") == "partially_correct" or mech["completeness"] == "incomplete":
        return "PARTIAL"
    if semantic.get("unsupported_claims") == "material":
        return "UNSUPPORTED_ADDITION"
    if mech["citation_support"] != "supported":
        return "CORRECT_UNSUPPORTED"
    return "FULLY_CORRECT"
