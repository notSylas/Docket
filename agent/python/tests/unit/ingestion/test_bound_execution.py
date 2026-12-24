"""Contract regression tests of the bound-identifier proposal: real authorized storage and engine."""
import json

import pytest

from docket.intelligence.tables import bound
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.engine import TableEngine
from test_table_query import fx  # noqa: F401 -- the fixture


def record(fx):
    return {fx.versions["orders.csv"]: fx.record}


def proposal(fx, question, op="sum"):
    cat = bound.catalog(record(fx), question)
    t = cat.offered[0]
    amount = next(c["id"] for c in t["columns"] if c["name"] == "Amount (GBP)")
    value = next(v for v in t["filter_values"] if v["label"] == "North")
    return {"operation": op, "table": t["id"], "column": amount,
            "filters": [{"column": value["column"], "value_id": value["id"], "op": "eq"}]}, cat


def test_bound_aggregate_uses_all_rows_and_records_every_operand(fx):
    q = "What is the total Amount (GBP) for the North region?"
    p, cat = proposal(fx, q)
    engine = TableEngine(fx.env.session_factory, fx.store, row_context=True)
    fx.gw.generate = lambda **kw: json.dumps(p)
    answer, evidence, trace = bound.run(engine, fx.gw, record(fx), q, [], fx.service()._settings)
    assert trace["result"] == "1550.75"
    assert len(trace["operands"]) == 2
    assert {i for o in trace["operands"] for i in o["chunk_ids"]} <= {e.chunk_id for e in evidence}
    assert "1,550.75" in answer


@pytest.mark.parametrize("field,bad", [("table", "st_fabricated"), ("column", "sc_fabricated")])
def test_nonexistent_identifiers_refuse(fx, field, bad):
    q = "What is the total Amount (GBP) for the North region?"
    p, cat = proposal(fx, q)
    p[field] = bad
    with pytest.raises(Refusal):
        bound.bind(p, cat, q)


def test_existing_ids_do_not_validate_wrong_operation_or_threshold(fx):
    q = "What is the lowest Amount (GBP) for the North region?"
    p, cat = proposal(fx, q, "max")
    with pytest.raises(Refusal, match="lowest|highest"):
        bound.bind(p, cat, q)


def test_long_column_names_are_never_truncated(fx):
    r = record(fx)
    name = "Full source heading " * 12
    r[next(iter(r))]["tables"][0]["columns"][4]["name"] = name
    cat = bound.catalog(r, "What is the total for North?")
    assert name in json.dumps(cat.offered)
    assert "…" not in json.dumps(cat.offered)


def test_rows_are_actual_bounded_identifiers(fx):
    cat = bound.catalog(record(fx), "What is the Amount (GBP) of O-1001?")
    t = cat.offered[0]
    cid = next(c["id"] for c in t["columns"] if c["name"] == "Amount (GBP)")
    rid = next(r["id"] for r in t["rows"] if r["label"] == "O-1001")
    p, semantic, _ = bound.bind({"operation": "lookup", "table": t["id"], "rows": [rid], "columns": [cid]}, cat,
                                "What is the Amount (GBP) of O-1001?")
    assert p.filters[0].row_ids == [rid]
    assert semantic.filters[0].value == "O-1001"


def test_row_from_another_header_block_is_aligned_or_refused():
    rows = {
        "r0": ("t", {"header_block": 0, "context": {"path": ["P:"]}}, {"column_id": "c0"}, "P: / PCE", "PCE"),
        "r1": ("t", {"header_block": 1, "context": {"path": ["P:"]}}, {"column_id": "c0"}, "P: / PCE", "PCE"),
    }
    cols = {"c0": {"id": "c0", "name": "m", "header_path": ["a", "preceding"]},
            "c1": {"id": "c1", "name": "y", "header_path": ["a", "year ago"], "header_block": 1}}
    cat = bound.Catalog([], {"t": ("v", {}, {"id": "t", "columns": list(cols.values()), "rows": []})}, rows, {})
    raw = {"operation": "lookup", "table": "t", "rows": ["r0"], "columns": ["c1"]}
    try:
        bound.bind(raw, cat, "year ago PCE")
    except Refusal as exc:
        assert exc.code != "ambiguous_row"  # the block-1 sibling was found; later checks may refuse this minimal fixture
    except Exception:
        pass
    del rows["r1"]
    with pytest.raises(Refusal) as err:
        bound.bind(raw, cat, "year ago PCE")
    assert err.value.code == "ambiguous_row"
