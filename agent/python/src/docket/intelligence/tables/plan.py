"""The operation plan: the whole of what a caller (or a model) may ask for.

A closed set of operations over one table, columns named as the table names
them, and filter values. There is no expression, formula, code or query
language, and no way to pass a number to be calculated with.
"""

from __future__ import annotations

import json
import re
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, model_validator

from docket.intelligence.tables.errors import Refusal

MAX_FILTERS = 6
MAX_COLUMNS = 12
MAX_IN_VALUES = 12

_Name = Annotated[str, Field(min_length=1, max_length=4096)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Filter(_Strict):
    """A condition on one column. ``in`` selects several named rows at once (several months, several names):
    it carries ``values`` (two or more, all different) instead of ``value``, and the engine requires every listed
    value to match exactly one row (see `engine._matching`)."""

    column: _Name
    op: Literal["eq", "ne", "gt", "gte", "lt", "lte", "in"] = "eq"
    value: _Name | None = None
    values: Annotated[list[_Name], Field(min_length=2, max_length=MAX_IN_VALUES)] | None = None
    # Internal binding to actual source rows, after semantic validation. Legacy
    # callers omit this; it never substitutes for matching the source value.
    row_ids: Annotated[list[_Name], Field(min_length=1, max_length=MAX_IN_VALUES)] | None = None

    @model_validator(mode="after")
    def _one_form(self) -> "Filter":
        if self.op == "in":
            if self.values is None or self.value is not None:
                raise ValueError("an 'in' filter has `values` (a list) and no `value`")
            if len({v.strip().casefold() for v in self.values}) != len(self.values):
                raise ValueError("an 'in' filter lists each value once")
        elif self.value is None or self.values is not None:
            raise ValueError("this filter has one `value` and no `values`")
        return self

    @property
    def texts(self) -> list[str]:
        """The value(s) the filter names, as written."""
        return list(self.values) if self.op == "in" else [self.value]  # type: ignore[list-item]

    @property
    def shown(self) -> str:
        return ", ".join(self.texts)


class Side(_Strict):
    """One value: a column of the single row the filters pick out."""

    filters: Annotated[list[Filter], Field(min_length=1, max_length=MAX_FILTERS)]
    column: _Name

    @model_validator(mode="after")
    def _single_row(self) -> "Side":
        _no_in(self.filters, "a side of a difference or comparison")
        return self


def _no_in(filters: list[Filter], where: str) -> None:
    if any(f.op == "in" for f in filters):
        raise ValueError(f"an 'in' filter selects several rows; {where} needs exactly one row")


def _at_most_one_in(filters: list[Filter]) -> None:
    if sum(f.op == "in" for f in filters) > 1:
        raise ValueError("at most one 'in' filter per plan")


class _Plan(_Strict):
    table: _Name


class Lookup(_Plan):
    """Columns of exactly one row."""

    operation: Literal["lookup"]
    filters: Annotated[list[Filter], Field(min_length=1, max_length=MAX_FILTERS)]
    columns: Annotated[list[_Name], Field(min_length=1, max_length=MAX_COLUMNS)]

    @model_validator(mode="after")
    def _single_row(self) -> "Lookup":
        _no_in(self.filters, "a lookup")
        return self


class Select(_Plan):
    """Columns of every row matching the filters."""

    operation: Literal["filter"]
    filters: Annotated[list[Filter], Field(min_length=1, max_length=MAX_FILTERS)]
    columns: Annotated[list[_Name], Field(min_length=1, max_length=MAX_COLUMNS)]

    @model_validator(mode="after")
    def _checked(self) -> "Select":
        _at_most_one_in(self.filters)
        return self


class Aggregate(_Plan):
    operation: Literal["sum", "average", "min", "max"]
    column: _Name
    filters: Annotated[list[Filter], Field(max_length=MAX_FILTERS)] = []

    @model_validator(mode="after")
    def _checked(self) -> "Aggregate":
        _at_most_one_in(self.filters)
        return self


class RowAggregate(_Plan):
    """An aggregate ACROSS columns of exactly one row (the three degree columns of one year; the twelve month columns of one
    year): ``row_sum``, ``row_average``, ``row_min`` or ``row_max``. A minimum or maximum names every column that holds it."""

    operation: Literal["row_sum", "row_average", "row_min", "row_max"]
    filters: Annotated[list[Filter], Field(min_length=1, max_length=MAX_FILTERS)]
    columns: Annotated[list[_Name], Field(min_length=2, max_length=MAX_COLUMNS)]

    @model_validator(mode="after")
    def _single_row(self) -> "RowAggregate":
        _no_in(self.filters, "an aggregate across columns")
        if len({c.strip().casefold() for c in self.columns}) != len(self.columns):
            raise ValueError("each column is listed once")
        return self


class ExtremumLookup(_Plan):
    """A dependent two-step: the ONE row holding the highest (``pick`` "max") or lowest ("min") value of the ``by`` column
    (signed, so -0.9 is lower than 0.4; printed total or subtotal lines are never candidates), then the ``columns`` of that
    row ("the full-year sales of the store with the weakest growth"). ``filters`` (optional) restrict the rows that compete.
    A tie for the extreme is a clarification, never a pick."""

    operation: Literal["extremum_lookup"]
    pick: Literal["max", "min"]
    by: _Name
    columns: Annotated[list[_Name], Field(min_length=1, max_length=MAX_COLUMNS)]
    filters: Annotated[list[Filter], Field(max_length=MAX_FILTERS)] = []

    @model_validator(mode="after")
    def _checked(self) -> "ExtremumLookup":
        _no_in(self.filters, "an extremum lookup")
        if self.by.strip().casefold() in {c.strip().casefold() for c in self.columns}:
            raise ValueError("the column that ranks the rows is not one of the columns returned (use max or min for that)")
        if len({c.strip().casefold() for c in self.columns}) != len(self.columns):
            raise ValueError("each column is listed once")
        return self


class Count(_Plan):
    """Matching rows; with ``column``, those of them that have a value in it."""

    operation: Literal["count"]
    column: _Name | None = None
    filters: Annotated[list[Filter], Field(max_length=MAX_FILTERS)] = []

    @model_validator(mode="after")
    def _checked(self) -> "Count":
        _at_most_one_in(self.filters)
        return self


class GroupBy(_Plan):
    """An aggregate of one measure column per value of a group column (the energy of each month, the revenue of each region).
    ``pick`` keeps only the group with the largest or the smallest aggregate (the month with the highest total): grouped
    aggregation and argmax or argmin are one operation, so the group an answer names is the one the figure belongs to."""

    operation: Literal["group"]
    group_by: _Name
    aggregate: Literal["sum", "average", "min", "max", "count"]
    column: _Name | None = None  # the measure; absent only for a count of rows
    filters: Annotated[list[Filter], Field(max_length=MAX_FILTERS)] = []
    pick: Literal["all", "max", "min"] = "all"

    @model_validator(mode="after")
    def _checked(self) -> "GroupBy":
        _at_most_one_in(self.filters)
        if self.aggregate != "count" and not self.column:
            raise ValueError("a grouped aggregate other than a count names the measure `column`")
        if self.column and self.column.strip().casefold() == self.group_by.strip().casefold():
            raise ValueError("the measure and the group are different columns")
        return self


class ColumnsSum(_Plan):
    """The sum of every value in two or more columns over the selected rows (the three yearly columns of every line):
    an aggregate across columns AND rows. All the columns must be in one unit; one row of several columns is `row_sum`."""

    operation: Literal["columns_sum"]
    columns: Annotated[list[_Name], Field(min_length=2, max_length=MAX_COLUMNS)]
    filters: Annotated[list[Filter], Field(max_length=MAX_FILTERS)] = []

    @model_validator(mode="after")
    def _checked(self) -> "ColumnsSum":
        _at_most_one_in(self.filters)
        if len({c.strip().casefold() for c in self.columns}) != len(self.columns):
            raise ValueError("each column is listed once")
        return self


class Pairwise(_Plan):
    """``difference``: left minus right. ``compare``: which is greater."""

    operation: Literal["difference", "compare"]
    left: Side
    right: Side


Plan = Union[Lookup, Select, Aggregate, RowAggregate, Count, Pairwise, GroupBy, ColumnsSum, ExtremumLookup]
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
        raise Refusal("unsupported", "no supported table operation answers this question", category="not_applicable")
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
    elif isinstance(plan, ExtremumLookup):
        wanted = [plan.by, *plan.columns]
    elif isinstance(plan, (Lookup, Select, RowAggregate, ColumnsSum)):
        wanted = list(plan.columns)
    elif isinstance(plan, GroupBy):
        wanted = [plan.group_by, *([plan.column] if plan.column else [])]
    else:
        wanted = [plan.column] if plan.column else []
    return list(dict.fromkeys([*wanted, *(f.column for f in plan_filters(plan))]))
