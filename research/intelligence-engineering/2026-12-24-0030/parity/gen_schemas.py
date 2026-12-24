#!/usr/bin/env python3
"""Write the language-neutral JSON Schemas (draft 2020-12) for the verified pipeline's typed contracts into ./schemas, and
validate every golden case's expected/input against them.

`plan.schema.json` is generated from the live pydantic models (`docket.services.tables.plan`), so it cannot drift from the engine.
The other schemas are written out here from the real Python structures; closed code sets (violation codes, refusal codes,
answer outcomes) are read from the live Python constants, so they cannot drift.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3] / "services" / "document-worker" / "src"))
OUT = HERE / "schemas"
D = "https://json-schema.org/draft/2020-12/schema"
DEC = {"type": "string", "pattern": r"^-?\d+(\.\d+)?$", "description": "Decimal printed with format(x, 'f'): no exponent, no thousands separators."}


def schemas() -> dict[str, dict]:
    from docket.services.query import citation_audit as ca, direction
    from docket.services.tables import errors
    from docket.services import outcome
    from docket.services.tables.plan import _ADAPTER

    violation_codes = sorted({ca.UNAUTHORIZED, ca.UNCITED, ca.NUMERIC, ca.OPERAND, ca.IRRELEVANT, ca.UNKNOWN, ca.INJECTION, ca.INJECTION_SOLE,
                              ca.CONFLICT, ca.OFF_TOPIC, ca.UNBOUND, ca.EXTREMUM, ca.AMBIGUOUS, ca.CELL_UNBOUND, ca.UNIT_MISMATCH, ca.DIRECTED,
                              *direction.CODES})
    plan = _ADAPTER.json_schema()
    plan.update({"$schema": D, "$id": "docket/plan.schema.json", "title": "Plan (source: services/tables/plan.py, generated from pydantic)"})
    s: dict[str, dict] = {"plan": plan}
    s["fact"] = {
        "$schema": D, "$id": "docket/fact.schema.json", "title": "Fact (source: crates/docketd/src/kernel/store.rs Fact + provenance.rs Value)",
        "type": "object", "required": ["question"], "additionalProperties": False,
        "properties": {"question": {"type": "string", "description": "the standalone question put to the library"},
                       "value": {"oneOf": [{"type": "null"}, {"type": "object", "required": ["number", "unit"], "additionalProperties": False,
                                 "properties": {"number": DEC, "unit": {"type": ["string", "null"], "description": "ISO currency code, 'percent', or null"}}}]},
                       "versions": {"type": "array", "items": {"type": "string"}, "description": "evidence version ids the figure rests on"},
                       "cites": {"type": "array", "items": {"$ref": "citation.schema.json"}}}}
    s["citation"] = {"$schema": D, "$id": "docket/citation.schema.json", "title": "Citation tag (source: query/citations.py CITATION_TAG_RE)",
                     "type": "object", "required": ["chunk_id", "citation_label"], "properties": {
                         "chunk_id": {"type": "string"}, "citation_label": {"type": "string", "description": "e.g. '[report.pdf #a1b2c3d4e5f6]'"},
                         "evidence_version_id": {"type": "string"}}}
    s["evidence"] = {
        "$schema": D, "$id": "docket/evidence.schema.json", "title": "Evidence passage (source: infra/retrieval/resolver.py ResolvedEvidence)",
        "type": "object", "required": ["chunk_id", "text", "source_display_name", "evidence_version_id", "citation_label"], "additionalProperties": False,
        "properties": {"chunk_id": {"type": "string"}, "text": {"type": "string"}, "source_display_name": {"type": "string"},
                       "evidence_version_id": {"type": "string"}, "heading": {"type": ["string", "null"]}, "citation_label": {"type": "string"},
                       "source_id": {"type": "string"}, "formula_regions": {"type": "array", "items": {"type": "object"}},
                       "location": {"type": ["string", "null"], "description": "metadata, never evidence"},
                       "sheet": {"type": ["string", "null"]}, "context": {"type": "array", "items": {"type": "string"}},
                       "provisional": {"type": "boolean"}}}
    s["violation"] = {
        "$schema": D, "$id": "docket/violation.schema.json", "title": "Violation (source: query/citation_audit.py _violation, query/direction.py)",
        "type": "object", "required": ["code", "detail"], "properties": {"code": {"enum": violation_codes}, "detail": {"type": "string"},
        "figures": {"type": "array", "items": DEC, "description": "direction.py findings only (before they are folded into a violation)"}}}
    s["audit_record"] = {
        "$schema": D, "$id": "docket/audit_record.schema.json", "title": "Audit record (source: citation_audit.audit return value)",
        "type": "object", "required": ["violations", "unauthorized", "rejected", "checked"], "properties": {
            "violations": {"type": "array", "items": {"$ref": "violation.schema.json"}}, "unauthorized": {"type": "boolean"},
            "rejected": {"type": "array", "items": {"type": "string"}, "description": "chunk ids"},
            "checked": {"type": "object", "properties": {"unsupported_figures": {"type": "array", "items": DEC},
                                                         "derivations": {"type": "array", "items": {"$ref": "derived_result.schema.json"}}}}}}
    s["derived_result"] = {
        "$schema": D, "$id": "docket/derived_result.schema.json", "title": "DerivedResult (source: query/derivation.py Derivation.record)",
        "type": "object", "required": ["value", "operation", "tier", "displayed_decimals", "rounding", "operands"], "additionalProperties": False,
        "properties": {"value": DEC, "operation": {"enum": ["sum", "diff", "ratio", "percent", "percent_of", "product", "pct_change", "mean", "count"],
                                                   "description": "open in Python (_apply/_OPS_OF_CLASS): extend when a port adds an operation"},
                       "tier": {"type": "integer"}, "displayed_decimals": {"type": "integer", "minimum": 0},
                       "rounding": {"enum": ["rounded", "truncated"]},
                       "operands": {"type": "array", "maxItems": 10, "items": {"type": "object", "required": ["value", "from"], "additionalProperties": False,
                                    "properties": {"value": DEC, "from": {"enum": ["passage", "question", "derived", "answer"]}}}}}}
    s["withheld"] = {"$schema": D, "$id": "docket/withheld.schema.json", "title": "Withheld (source: query/enforcement.py Withheld); null when nothing is withheld",
                     "oneOf": [{"type": "null"}, {"type": "object", "required": ["text", "withdrawn", "removed"], "additionalProperties": False,
                               "properties": {"text": {"type": "string"}, "withdrawn": {"type": "boolean"}, "removed": {"type": "integer", "minimum": 0}}}]}
    s["refusal"] = {"$schema": D, "$id": "docket/refusal.schema.json", "title": "Refusal (source: services/tables/errors.py)",
                    "type": "object", "required": ["code", "is_limitation"], "properties": {
                        "code": {"enum": sorted(errors.LIMITATIONS | errors.FALLBACKS)}, "message": {"type": "string"}, "is_limitation": {"type": "boolean"}}}
    s["answer_outcome"] = {"$schema": D, "$id": "docket/answer_outcome.schema.json", "title": "AnswerOutcome (source: services/outcome.py; Rust: docket-proto turn.rs)",
                           "enum": sorted(outcome.OUTCOMES)}
    s["period_spec"] = {
        "$schema": D, "$id": "docket/period_spec.schema.json", "title": "period_scope.Spec",
        "type": "object", "required": ["kind", "text"], "additionalProperties": False,
        "properties": {"kind": {"enum": ["half", "quarter", "range", "ytd", "relative", "firstn", "lastn", "ending"]}, "text": {"type": "string"},
                       "index": {"type": ["integer", "null"]}, "months": {"type": ["array", "null"], "items": {"type": "integer", "minimum": 1, "maximum": 12}},
                       "fiscal": {"type": ["boolean", "null"]}, "year": {"type": ["integer", "null"]}, "end": {"type": ["integer", "null"]},
                       "shift": {"type": "integer"}, "same_months_last_year": {"type": "boolean"}, "fy_label": {"type": "boolean"}}}
    s["operation_result"] = {
        "$schema": D, "$id": "docket/operation_result.schema.json", "title": "Table OperationResult, identity-free projection used by the parity goldens (source: tables/engine.py)",
        "type": "object", "oneOf": [
            {"required": ["refusal"], "properties": {"refusal": {"$ref": "refusal.schema.json"}}},
            {"required": ["operation", "value", "verification", "operands"], "properties": {
                "refusal": {"type": "null"}, "operation": {"type": "string"}, "value": {"type": ["string", "null"]}, "unit": {"type": ["string", "null"]},
                "relation": {"enum": ["greater", "less", "equal", None]}, "rounded": {"type": ["string", "null"]},
                "verification": {"enum": ["verified", "inferred", "unchecked"]}, "row_count": {"type": "integer"},
                "operands": {"type": "array", "items": {"type": "object", "required": ["role", "column", "original"], "properties": {
                    "role": {"enum": ["value", "left", "right", "listed", "ranked"]}, "column": {"type": "string"}, "original": {"type": ["string", "null"]},
                    "number": {"type": ["string", "null"]}, "unit": {"type": ["string", "null"]}}}},
                "notes": {"type": "array", "items": {"type": "string"}}, "rendered_text": {"type": "string"}}}]}
    return s


def main() -> int:
    OUT.mkdir(exist_ok=True)
    sc = schemas()
    for name, doc in sc.items():
        (OUT / f"{name}.schema.json").write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print("wrote", len(sc), "schemas to", OUT)
    try:
        import jsonschema
        from referencing import Registry, Resource
    except ImportError:
        print("jsonschema not installed: golden validation skipped")
        return 0
    reg = Registry().with_resources([(d["$id"].replace("docket/", ""), Resource.from_contents(d)) for d in sc.values()])
    def check(schema_name, instance, label):
        try:
            jsonschema.Draft202012Validator(sc[schema_name], registry=reg).validate(instance)
            return 0
        except jsonschema.ValidationError as e:
            print("INVALID", label, "->", schema_name, e.message[:120])
            return 1
    bad = n = 0
    g = HERE / "golden"
    for c in json.loads((g / "enforcement.json").read_text())["cases"]:
        n += 1; bad += check("withheld", c["expected"], "enforcement:" + c["name"])
    for c in json.loads((g / "citation_audit.json").read_text())["cases"]:
        n += 1; bad += check("audit_record", c["expected"], "audit:" + c["name"])
        for v in c["expected"]["violations"]:
            n += 1; bad += check("violation", v, "audit-violation:" + c["name"])
    for c in json.loads((g / "direction_role.json").read_text())["cases"]:
        for v in c["expected"]:
            n += 1; bad += check("violation", {"code": v["code"], "detail": v["detail"], "figures": v["figures"]}, "direction:" + c["name"])
    for c in json.loads((g / "derivation.json").read_text())["cases"]:
        for v in (c["expected"].get("verified") or {}).values() if isinstance(c["expected"], dict) else ():
            n += 1; bad += check("derived_result", v, "derivation:" + c["name"])
    for c in json.loads((g / "period_scope.json").read_text())["cases"]:
        if c["name"].startswith("requested:") and c["expected"]:
            n += 1; bad += check("period_spec", c["expected"], c["name"])
    for c in json.loads((g / "table_operations.json").read_text())["cases"]:
        n += 1; bad += check("operation_result", c["expected"], "table:" + c["name"])
        if "extra" not in c["input"]["plan"]:
            if c["name"] != "plan_invalid_extra_field":
                n += 1; bad += check("plan", {"table": "T1", **c["input"]["plan"]}, "plan:" + c["name"])
    print(f"validated {n} instances, {bad} invalid")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
