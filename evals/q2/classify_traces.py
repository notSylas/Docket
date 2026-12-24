"""Q2 deterministic failure-stage classifier over RECORDED regression traces (no model call, no library access).

  PY -I classify_traces.py CLOSURE_DIR OUT.json [--key ANSWERS.json]

For every (run, case) graded other than strict_correct / control_ok it assigns ONE failure stage using only features the
recorded diagnostic trace carries (route, plan refusal, candidate tables, violation codes, status), in this order:

  retrieval        the recorded evidence never contained a document the case needs (needs --key; offline diagnostic only)
  conversation     no worker trace at all: the kernel answered or asked for clarification before the document path ran
  table_selection  table route, but no table was chosen / offered
  plan             the recorded plan was refused or is not an operation the question asks for
                   sub-class: unsupported_operation | ungrounded_value (entity/period/measure) | operation_mismatch
  execution        a validated plan executed and the answer is wrong, or it answered a different measure than asked
  verification     the answer carried a violation code (figure unsupported, role/direction, extremum, ...)
  presentation     verified content, but status or wording stops short (partial status on a complete answer, missing unit)
  other            none of the above fits

The optional gold key is used ONLY for the retrieval check and to print the expected answer beside the class; the class of a
case never depends on whether its answer was right except through the graded label that the regression already assigned.
Classification is by trace features, never by case id. The mechanism name says whether a general fix class exists.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

RUNS = ["regression43", "regression43_final2", "regression43_final3", "regression43_final4", "regression43_final5"]
GOOD = {"strict_correct", "control_ok"}
PLAN_CODES = {"plan_mismatch", "unsupported", "none"}


def find_trace(node):
    """The worker diagnostic trace, wherever the kernel nested it."""
    if isinstance(node, dict):
        if node.get("schema") == "docket.diag_trace/1":
            return node
        for v in node.values():
            t = find_trace(v)
            if t is not None:
                return t
    elif isinstance(node, list):
        for v in node:
            t = find_trace(v)
            if t is not None:
                return t
    return None


def classify(grade: str, status: str, trace: dict | None, need_docs: set[str] | None) -> dict:
    if trace is None:
        return {"stage": "conversation", "sub": "no_worker_trace", "mechanism": "context_binding_or_unit_scale_before_document_path", "general": True}
    plan = trace.get("plan") or {}
    dec = trace.get("decision") or {}
    route = (trace.get("bindings") or {}).get("route")
    codes = list(dec.get("violation_codes") or [])
    refusal = plan.get("refusal") or {}
    tables = trace.get("candidate_tables") or []
    if need_docs:
        seen = {(c.get("document") or "") for c in (trace.get("evidence_selected") or [])} | {(c.get("document") or "") for c in ((trace.get("retrieval") or {}).get("fused") or [])}
        if seen and not (need_docs & seen):
            return {"stage": "retrieval", "sub": "no_needed_document_in_evidence", "mechanism": "scope_or_retrieval", "general": True, "route": route}
    base = {"route": route, "codes": codes}
    if route == "table" or plan:
        if refusal:
            code = refusal.get("code")
            raw = (plan.get("proposed_raw") or "")
            if code == "unsupported" or '"operation": "none"' in raw:
                return {**base, "stage": "plan", "sub": "unsupported_operation", "mechanism": "typed_operation_coverage", "general": True}
            if refusal.get("ungrounded"):
                return {**base, "stage": "plan", "sub": "ungrounded_value", "mechanism": "candidate_bound_resolution", "general": True}
            return {**base, "stage": "plan", "sub": "operation_mismatch", "mechanism": "typed_plan_validation", "general": True}
        if route == "table" and not tables:
            return {**base, "stage": "table_selection", "sub": "no_candidate_table", "mechanism": "table_selection", "general": True}
    if codes:
        sub = codes[0]
        mech = ("text_path_arithmetic_not_executed" if route in ("text", "multi_document") and "numeric_unsupported" in codes
                else "verification_authority" if any(c in codes for c in ("extremum_mismatch", "version_role_mismatch", "cell_unbound", "unit_mismatch"))
                else "citation_audit")
        return {**base, "stage": "verification", "sub": sub, "mechanism": mech, "general": True}
    if grade in ("wrong_confident", "wrong") and route == "multi_document":
        return {**base, "stage": "execution", "sub": "version_role_or_direction_reversed", "mechanism": "direction_and_version_role", "general": True}
    if grade in ("wrong_confident", "wrong"):
        return {**base, "stage": "execution", "sub": "answered_other_measure_or_entity", "mechanism": "output_measure_binding", "general": True}
    if status in ("complete", "answered") and grade in ("partial", "control_partial"):
        return {**base, "stage": "presentation", "sub": "complete_status_but_incomplete_content", "mechanism": "unit_hedge_completeness_rendering", "general": True}
    if status == "partial" and not codes:
        return {**base, "stage": "presentation", "sub": "partial_without_violation", "mechanism": "completeness_gate", "general": True,
                "completeness": dec.get("completeness")}
    return {**base, "stage": "other", "sub": status, "mechanism": "unclassified", "general": False}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("closure"); ap.add_argument("out"); ap.add_argument("--key", default="")
    a = ap.parse_args()
    key = json.loads(Path(a.key).read_text()) if a.key else {}
    rows = []
    for run in RUNS:
        base = Path(a.closure) / run
        graded = {}
        for line in (base / "graded.jsonl").read_text().splitlines():
            if line.strip():
                d = json.loads(line)
                graded[d["id"]] = d
        for cid, g in graded.items():
            if g["final"] in GOOD:
                continue
            rawp = base / "raw" / f"{cid}.json"
            trace = find_trace(json.loads(rawp.read_text())) if rawp.exists() else None
            need = set((key.get(cid) or {}).get("supporting_documents") or []) or None
            rows.append({"run": run, "id": cid, "grade": g["final"], "status": g["status"], **classify(g["final"], g["status"], trace, need),
                         "expected": (key.get(cid) or {}).get("expected_answer")})
    Path(a.out).write_text(json.dumps(rows, indent=1))
    by_run = defaultdict(Counter)
    for r in rows:
        by_run[r["run"]][r["stage"]] += 1
    for run, c in by_run.items():
        print(run, dict(c))


if __name__ == "__main__":
    main()
