"""The planner-facing JSON schema, derived from the execution models in `plan.py`.

One authoritative representation: `plan.Plan` is what the engine accepts, and this module only *compiles* its
pydantic JSON schema into what a constrained decoder can enforce, so a plan the model is allowed to write is a
plan `parse_plan` accepts (and conversely). What the compilation changes, and nothing else:

- every operation is its own branch (`oneOf` on the `operation` constant), so a field that belongs to another
  operation (``left``/``right`` on a sum, ``columns`` on a count) cannot be written;
- `$ref`s are inlined and annotation-only keys (title, description, default) removed;
- an optional field is simply absent from `required` (the null alternative pydantic adds is dropped);
- a filter is one of two forms: ``value`` for every operator but ``in``, ``values`` for ``in``;
- internal binding fields (``row_ids``) are not offered to a model;
- ``table`` is restricted to the labels actually offered, and the ``{"operation": "none"}`` refusal form is added;
- ``operation`` is written first, so the decoder commits to it before it fills the operands.
"""

from __future__ import annotations

from copy import deepcopy

from docket.intelligence.tables.plan import _ADAPTER

_DROP = {"title", "description", "default", "discriminator"}
_INTERNAL = {"row_ids"}
_VALUE_OPS = ["eq", "ne", "gt", "gte", "lt", "lte"]


def _inline(node, defs):
    if isinstance(node, dict):
        if "$ref" in node:
            return _inline(deepcopy(defs[node["$ref"].rsplit("/", 1)[-1]]), defs)
        out = {}
        for key, value in node.items():
            if key in _DROP or key == "$defs":
                continue
            out[key] = _inline(value, defs)
        any_of = out.get("anyOf")
        if any_of is not None:  # Optional[X]: absent instead of null
            rest = [b for b in any_of if b != {"type": "null"}]
            if len(rest) == 1 and len(any_of) == 2:
                out.pop("anyOf")
                out.update(rest[0])
        return out
    if isinstance(node, list):
        return [_inline(item, defs) for item in node]
    return node


def _filter_forms(flt: dict, *, several: bool) -> dict:
    """``several``: whether an ``in`` filter is allowed here (not for a lookup, nor a side of a pairwise operation,
    which `plan.py` rejects: they need exactly one row)."""
    props = flt["properties"]
    column = props["column"]
    common = {"additionalProperties": False}
    single = {**common, "type": "object", "properties": {"column": column, "op": {"enum": _VALUE_OPS}, "value": props["value"]},
              "required": ["column", "op", "value"]}
    many = {**common, "type": "object", "properties": {"column": column, "op": {"enum": ["in"]}, "values": props["values"]},
            "required": ["column", "op", "values"]}
    return {"oneOf": [single, many]} if several else single


def _branch(branch: dict, tables: list[str]) -> dict:
    props = {k: v for k, v in branch["properties"].items() if k not in _INTERNAL}
    props["table"] = {"enum": tables}
    ordered = {"operation": props.pop("operation"), "table": props.pop("table"), **props}
    required = ["operation", "table", *[r for r in branch.get("required", []) if r not in ("operation", "table")]]
    return {"type": "object", "properties": ordered, "required": required, "additionalProperties": False}


def _swap_filters(node, form):
    if isinstance(node, dict):
        if node.get("type") == "object" and set(node.get("properties", {})) >= {"column", "op", "value", "values"}:
            return deepcopy(form)
        return {k: _swap_filters(v, form) for k, v in node.items()}
    if isinstance(node, list):
        return [_swap_filters(v, form) for v in node]
    return node


def plan_json_schema(tables: int, *, combine: bool = False, period_combines: bool = False, operations: frozenset[str] | None = None,
                     columns: list[str] | None = None) -> dict:
    """The schema for one planner call that offers tables T1..T{tables}. With `combine`, one more form is allowed:
    two or three ordinary single-table plans (`parts`) plus how their figures are combined (see `combine.py`).
    `operations`: when given, only these single-table operations may be written (the others are not offered), which is
    how a question that asks for "the highest" cannot be planned as a lookup. A combine and the refusal stay available."""
    raw = _ADAPTER.json_schema()
    defs = raw.get("$defs", {})
    labels = [f"T{n}" for n in range(1, max(tables, 1) + 1)]
    branches = []
    for item in raw["oneOf"]:
        branch = _inline(item, defs)
        several = branch["properties"]["operation"].get("const") not in ("lookup", "extremum_lookup") and "left" not in branch["properties"]
        branch = _swap_filters(branch, _filter_forms(_inline(defs["Filter"], defs), several=several))
        branches.append(_branch(branch, labels))
    if operations is not None:
        kept = []
        for b in branches:
            op = b["properties"]["operation"]
            names = [op["const"]] if "const" in op else list(op.get("enum", []))
            names = [n for n in names if n in operations]
            if names:
                b["properties"]["operation"] = {"enum": names}
                kept.append(b)
        branches = kept or branches
    none = {"type": "object", "properties": {"operation": {"enum": ["none"]}}, "required": ["operation"],
            "additionalProperties": False}
    if combine:
        from docket.intelligence.tables.combine import COMBINES, MAX_PARTS, PERIOD_COMBINES

        kinds = [k for k in COMBINES if period_combines or k not in PERIOD_COMBINES]

        part = {"oneOf": [deepcopy(b) for b in branches]}
        branches = [*branches, {
            "type": "object",
            "properties": {"operation": {"enum": ["combine"]}, "combine": {"enum": kinds},
                           "parts": {"type": "array", "items": part, "minItems": 2, "maxItems": MAX_PARTS}},
            "required": ["operation", "combine", "parts"], "additionalProperties": False}]
    schema = {"oneOf": [*branches, none]}
    return _enumerate_columns(schema, columns) if columns else schema


def _enumerate_columns(node, names: list[str]):
    """Typed candidate set: a column the planner writes (a figure column, a filter column, a grouping column) can only be one of
    the names the offered tables list, so a row value written as a column ("Frozen meals" for a row of a product table) or an
    invented heading cannot be decoded. Row VALUES stay free text (they are grounded in the question by the validators)."""
    if isinstance(node, dict):
        out = {}
        for key, value in node.items():
            if key in ("column", "group_by", "by") and isinstance(value, dict) and value.get("type") == "string":
                out[key] = {"enum": list(names)}
            elif key == "columns" and isinstance(value, dict) and value.get("type") == "array":
                out[key] = {**value, "items": {"enum": list(names)}}
            else:
                out[key] = _enumerate_columns(value, names)
        return out
    if isinstance(node, list):
        return [_enumerate_columns(v, names) for v in node]
    return node
