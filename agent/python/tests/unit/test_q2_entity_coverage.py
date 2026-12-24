"""Q2 (deterministic, not yet model-verified): an entity named in the question is covered when the row used is that entity's own printed
total line ("Subtotal - X"); it is NOT covered by a longer or different entity, and an unused row still counts as uncovered."""

from __future__ import annotations

from types import SimpleNamespace

from docket.intelligence.tables import requirements as rq
from docket.intelligence.tables.plan import Lookup


def _row(rid, label, value):
    return {"id": rid, "cells": [{"column_id": "c0", "value": label, "value_type": "text", "text": label}, {"column_id": "c1", "value": value, "value_type": "number", "text": value}]}


def _table(labels):
    return {"id": "t", "columns": [{"id": "c0", "name": "Directorate", "index": 0}, {"id": "c1", "name": "Jul", "index": 1}],
            "rows": [_row(f"r{i}", label, str(10 + i)) for i, label in enumerate(labels)]}


def _result(table, used_ids):
    plan = Lookup(operation="lookup", table="t", columns=["Jul"], filters=[{"column": "Directorate", "op": "eq", "value": "x"}])
    operand = SimpleNamespace(column="Jul", chunk_ids=["chk"], number=None, row_id=used_ids[0], adjustment=None)
    return SimpleNamespace(plan=plan, operands=[operand], operation="lookup", row_ids=used_ids, row_labels={}, table={"document": "d.pdf"},
                           unit="GBP thousands", revision=None, answer_status="complete", relation=None)


def _entity(reqs):
    return [r for r in reqs if r["kind"] == "entity"]


def test_subtotal_line_of_the_named_entity_covers_it():
    table = _table(["Environment and Highways", "Subtotal - Environment and Highways", "Libraries"])
    out = _entity(rq.check("What was the total spend of the Environment and Highways directorate in July?", _result(table, ["r1"]), table))
    assert out and all(r["satisfied"] for r in out)


def test_en_dash_and_plain_total_prefix_also_cover():
    table = _table(["Libraries", "Total \u2013 Libraries"])
    out = _entity(rq.check("What was spent on Libraries in July?", _result(table, ["r1"]), table))
    assert out and all(r["satisfied"] for r in out)


def test_a_different_entity_total_does_not_cover():
    table = _table(["Libraries", "Subtotal - Libraries and Archives"])
    out = _entity(rq.check("What was spent on Libraries in July?", _result(table, ["r1"]), table))
    assert out and not any(r["satisfied"] for r in out)


def test_unused_row_is_still_uncovered():
    table = _table(["Libraries", "Highways"])
    out = _entity(rq.check("What was spent on Libraries in July?", _result(table, ["r1"]), table))
    assert out and not any(r["satisfied"] for r in out)


def test_the_entity_row_itself_still_covers():
    table = _table(["Libraries", "Highways"])
    out = _entity(rq.check("What was spent on Libraries in July?", _result(table, ["r0"]), table))
    assert out and all(r["satisfied"] for r in out)
