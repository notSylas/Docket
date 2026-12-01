"""The operation plan: the whole of what a caller (or a model) may ask for.

A closed set of operations over one table, columns named as the table names
them, and filter values. There is no expression, formula, code or query
language, and no way to pass a number to be calculated with.
"""

from __future__ import annotations

import json
import re
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from docket.services.tables.errors import Refusal

MAX_FILTERS = 6
MAX_COLUMNS = 12

_Name = Annotated[str, Field(min_length=1, max_length=200)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Filter(_Strict):
    column: _Name
    op: Literal["eq", "ne", "gt", "gte", "lt", "lte"] = "eq"
    value: _Name


class Side(_Strict):
    """One value: a column of the single row the filters pick out."""

    filters: Annotated[list[Filter], Field(min_length=1, max_length=MAX_FILTERS)]
    column: _Name


class _Plan(_Strict):
    table: _Name


class Lookup(_Plan):
    """Columns of exactly one row."""

    operation: Literal["lookup"]
    filters: Annotated[list[Filter], Field(min_length=1, max_length=MAX_FILTERS)]
    columns: Annotated[list[_Name], Field(min_length=1, max_length=MAX_COLUMNS)]


class Select(_Plan):
    """Columns of every row matching the filters."""

    operation: Literal["filter"]
    filters: Annotated[list[Filter], Field(min_length=1, max_length=MAX_FILTERS)]
    columns: Annotated[list[_Name], Field(min_length=1, max_length=MAX_COLUMNS)]


class Aggregate(_Plan):
    operation: Literal["sum", "average", "min", "max"]
    column: _Name
    filters: Annotated[list[Filter], Field(max_length=MAX_FILTERS)] = []


class Count(_Plan):
    """Matching rows; with ``column``, those of them that have a value in it."""

    operation: Literal["count"]
    column: _Name | None = None
    filters: Annotated[list[Filter], Field(max_length=MAX_FILTERS)] = []


class Pairwise(_Plan):
    """``difference``: left minus right. ``compare``: which is greater."""

    operation: Literal["difference", "compare"]
    left: Side
    right: Side


Plan = Union[Lookup, Select, Aggregate, Count, Pairwise]
_ADAPTER: TypeAdapter = TypeAdapter(Annotated[Plan, Field(discriminator="operation")])


def parse_plan(raw: str | dict) -> Plan:
    """A validated plan, or `Refusal("invalid_plan" | "unsupported")`."""
    data = raw
    if isinstance(raw, str):
        text = raw.strip()
        if text.startswith("```"):
            text = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", text).strip()
        try:
            data = json.loads(text)
        except ValueError:
            raise Refusal("invalid_plan", "the plan is not valid JSON") from None
    if not isinstance(data, dict):
        raise Refusal("invalid_plan", "the plan is not a JSON object")
    if data.get("operation") == "none":
        raise Refusal("unsupported", "no supported table operation answers this question")
    try:
        return _ADAPTER.validate_python(data)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(map(str, e['loc'])) or 'plan'}: {e['msg']}" for e in exc.errors()[:4]
        )
        raise Refusal("invalid_plan", f"the plan is not valid ({problems})") from None


def plan_filters(plan: Plan) -> list[Filter]:
    if isinstance(plan, Pairwise):
        return [*plan.left.filters, *plan.right.filters]
    return list(plan.filters)


def plan_columns(plan: Plan) -> list[str]:
    """Every column name the plan mentions, filters included."""
    if isinstance(plan, Pairwise):
        wanted = [plan.left.column, plan.right.column]
    elif isinstance(plan, (Lookup, Select)):
        wanted = list(plan.columns)
    else:
        wanted = [plan.column] if plan.column else []
    return list(dict.fromkeys([*wanted, *(f.column for f in plan_filters(plan))]))
