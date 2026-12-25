"""The planner-facing schema is compiled from the execution models: what it admits, the engine's parser accepts."""

import json
from pathlib import Path

import jsonschema
import pytest

from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.plan import parse_plan
from docket.intelligence.tables.plan_schema import plan_json_schema

F = {"column": "Ward", "op": "eq", "value": "Maternity"}
IN = {"column": "Month", "op": "in", "values": ["June", "July"]}
SIDE = {"filters": [F], "column": "Cost"}

VALID = [
    {"operation": "lookup", "table": "T1", "filters": [F], "columns": ["Cost"]},
    {"operation": "filter", "table": "T1", "filters": [F, {"column": "x", "op": "gt", "value": "3"}], "columns": ["Cost"]},
    {"operation": "filter", "table": "T1", "filters": [IN], "columns": ["Cost"]},
    {"operation": "sum", "table": "T1", "column": "Cost"},
    {"operation": "max", "table": "T2", "column": "Cost", "filters": [F]},
    {"operation": "average", "table": "T1", "column": "Cost", "filters": [IN]},
    {"operation": "count", "table": "T1"},
    {"operation": "count", "table": "T1", "filters": [F], "column": "Cost"},
    {"operation": "difference", "table": "T1", "left": SIDE, "right": SIDE},
    {"operation": "compare", "table": "T1", "left": SIDE, "right": SIDE},
]
# structurally wrong: each used to be admitted by the old flat schema and refused later by the parser
INVALID = [
    {"operation": "max", "table": "T1", "column": "Cost", "left": {"column": "Ward", "filters": [F]}},   # f02
    {"operation": "sum", "table": "T1", "column": "Cost", "left": SIDE, "right": SIDE},                  # f09
    {"operation": "sum", "table": "T1", "column": "Harbor", "left": {"column": "Month", "filters": [IN]}},  # f12
    {"operation": "count", "table": "T1", "columns": ["Cost"]},
    {"operation": "lookup", "table": "T1", "filters": [IN], "columns": ["Cost"]},
    {"operation": "lookup", "table": "T1", "filters": [F]},
    {"operation": "difference", "table": "T1", "left": SIDE},
    {"operation": "difference", "table": "T1", "left": {"filters": [IN], "column": "c"}, "right": SIDE},
    {"operation": "sum", "table": "T1", "filters": [F]},
    {"operation": "sum", "table": "T1", "column": "Cost", "filters": [{"column": "a", "op": "in", "value": "x"}]},
    {"operation": "sum", "table": "T1", "column": "Cost", "filters": [{"column": "a", "op": "eq", "values": ["x", "y"]}]},
    {"operation": "sum", "table": "T1", "column": "Cost", "filters": [{"column": "a", "op": "in", "values": ["x"]}]},
    {"operation": "average", "table": "T1", "column": "Cost", "extra": 1},
]


def _schema_ok(plan, tables=2):
    return not list(jsonschema.Draft202012Validator(plan_json_schema(tables)).iter_errors(plan))


def _parser_ok(plan):
    try:
        parse_plan(plan)
        return True
    except Refusal:
        return False


@pytest.mark.parametrize("plan", VALID)
def test_valid_plans_are_admitted_by_both(plan):
    assert _parser_ok(plan) and _schema_ok(plan)


@pytest.mark.parametrize("plan", INVALID)
def test_structurally_wrong_plans_are_excluded_by_the_schema(plan):
    assert not _parser_ok(plan) and not _schema_ok(plan)


def test_none_is_a_branch():
    assert _schema_ok({"operation": "none"})


def test_no_operation_gets_another_operations_fields():
    for branch in plan_json_schema(1)["oneOf"]:
        assert branch.get("additionalProperties") is False
        assert branch["required"][0] == "operation" and list(branch["properties"])[0] == "operation"


def test_internal_binding_is_not_offered_to_a_model():
    assert "row_ids" not in json.dumps(plan_json_schema(1))


def test_recorded_model_output_agrees_with_parser():
    """Every recorded planner output: what the schema admits, the parser accepts (the schema never admits less than
    it should: parser-valid implies schema-valid)."""
    path = Path(__file__).resolve().parents[4] / "evals" / "semprobe" / "results" / "probe_live.jsonl"
    if not path.exists():
        pytest.skip("no recorded outputs")
    seen = 0
    for line in path.read_text().splitlines():
        raw = json.loads(line).get("raw")
        try:
            plan = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(plan, dict) or plan.get("operation") == "none":
            continue
        seen += 1
        if _parser_ok(plan) and plan.get("table") in {"T1", "T2"}:
            assert _schema_ok(plan), plan
    assert seen


def test_only_offered_table_labels_are_admitted():
    assert not _schema_ok({"operation": "sum", "table": "T3", "column": "Cost"}, tables=2)
    assert _schema_ok({"operation": "sum", "table": "T2", "column": "Cost"}, tables=2)


def test_schema_validity_is_not_semantic_correctness():
    """A plan can be admitted by the schema and the parser and still answer another question: the wrong measure,
    or the right two rows subtracted the wrong way round. The schema does not (cannot) catch these; the plan check and
    the oracle comparison do, so a valid structure is never treated as a verified plan."""
    wrong_measure = {"operation": "sum", "table": "T1", "column": "Revenue", "filters": [F]}
    reversed_pair = {"operation": "difference", "table": "T1",
                     "left": {"filters": [{"column": "Year", "op": "eq", "value": "FY2021"}], "column": "Cost"},
                     "right": {"filters": [{"column": "Year", "op": "eq", "value": "FY2024"}], "column": "Cost"}}
    for plan in (wrong_measure, reversed_pair):
        assert _parser_ok(plan) and _schema_ok(plan)


def test_default_planner_schema_cannot_write_another_operations_fields():
    """A20: `left`/`right` on a sum was writable, and then refused as an invalid plan."""
    from docket.intelligence.tables.query import _plan_schema

    validator = jsonschema.Draft202012Validator(_plan_schema(1))
    good = {"operation": "sum", "table": "T1", "column": "Amount"}
    assert not list(validator.iter_errors(good))
    assert list(validator.iter_errors({**good, "left": {"column": "Amount"}}))
    assert list(validator.iter_errors({"operation": "group_by", "table": "T1", "group_by": "A", "aggregate": "sum"}))
