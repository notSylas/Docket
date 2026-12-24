"""Python/Rust parity of the arithmetic seam, and the routing policy of `rust_execution`. No model, no store."""

from __future__ import annotations

import random
from dataclasses import asdict
from decimal import ROUND_HALF_UP, Decimal, localcontext
from pathlib import Path

import pytest

from docket.core.config import settings
from docket.intelligence.tables import executor
from docket.intelligence.tables.combine import combine_results
from docket.intelligence.tables.engine import Operand, OperationResult
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.units import Unit

_ROOT = Path(__file__).resolve().parents[4]
# only a build that has the `execute` subcommand (an older docketd would try to start as the daemon)
_BINARY = next((p for p in (_ROOT / "target/debug/docketd", _ROOT / "target/release/docketd")
                if p.is_file() and b"docketd execute" in p.read_bytes()), None)
needs_binary = pytest.mark.skipif(_BINARY is None, reason="docketd is not built (cargo build -p docketd)")


@pytest.fixture()
def mode(monkeypatch):
    def choose(name: str, binary: str | None = str(_BINARY)):
        monkeypatch.setattr(settings, "rust_execution", name)
        monkeypatch.setattr(settings, "rust_execution_bin", binary)

    yield choose
    executor._process.close()


def _request(values, unit=Unit(), **constraints):
    operands = [executor.operand(f"r{i}", v, unit, version_id="v") for i, v in enumerate(values)]
    return operands, {"authorized_versions": ["v"], "expected_operands": len(operands), **constraints}


def _number(rng: random.Random) -> Decimal:
    digits = rng.randrange(0, 10 ** rng.choice((1, 3, 6, 12, 20)))
    return Decimal(digits).scaleb(-rng.choice((0, 0, 1, 2, 4))) * rng.choice((1, 1, 1, -1))


def _outcome(call):
    try:
        return call()
    except (ZeroDivisionError, ArithmeticError):
        return "unsupported"
    except Refusal as refusal:
        return refusal.code


@needs_binary
@pytest.mark.parametrize("precision", [28, 60])
def test_random_arithmetic_matches_python_decimal_text_for_text(mode, precision):
    mode("rust")
    rng = random.Random(precision)
    checked = 0
    for _ in range(600):
        operation = rng.choice(("sum", "average", "min", "max", "difference", "divide", "percent_change", "percent_of_total",
                                "multiply", "round"))
        count = {"difference": 2, "divide": 2, "percent_change": 2, "percent_of_total": 2, "round": 1}.get(operation) or rng.randint(2, 9)
        values = [_number(rng) for _ in range(count)]
        places = rng.randint(0, 3)

        def reference():
            with localcontext() as context:
                context.prec = precision
                rounded = None
                if operation in ("sum", "average"):
                    result = sum(values, Decimal(0))
                    if operation == "average":
                        result = result / len(values)
                        keep = max(2, *(-min(v.as_tuple().exponent, 0) for v in values))
                        short = result.quantize(Decimal(1).scaleb(-keep), rounding=ROUND_HALF_UP)
                        rounded = None if short == result else format(short, "f")
                elif operation in ("min", "max"):
                    result = (min if operation == "min" else max)(values)
                elif operation == "multiply":
                    result = values[0]
                    for v in values[1:]:
                        result = result * v
                elif operation == "round":
                    result = values[0]
                    if -result.as_tuple().exponent > places:
                        rounded = format(result.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP), "f")
                else:
                    x, y = values
                    if operation == "difference":
                        result = x - y
                    elif operation == "divide":
                        if y == 0:
                            raise ZeroDivisionError
                        result = x / y
                    elif operation == "percent_change":
                        if x <= 0:
                            raise ZeroDivisionError
                        result = (y - x) / x * 100
                    else:
                        if y <= 0 or x < 0 or x > y:
                            raise ZeroDivisionError
                        result = x / y * 100
                return format(result, "f"), rounded

        def rust():
            operands, constraints = _request(values)
            computed = executor._ask(operation, operands, constraints,
                                     {"precision": precision, **({"places": places} if operation == "round" else {})})
            return computed.value, computed.rounded

        try:
            expected = _outcome(reference)
        except Exception:  # quantize beyond the context precision: Python cannot state it either
            continue
        assert _outcome(rust) == expected, (operation, values, places)
        checked += 1
    assert checked > 500


@needs_binary
def test_shadow_keeps_the_python_result_and_records_a_difference(mode):
    mode("shadow")
    result, record = executor.run("sum", lambda: executor.Computed(value="4"), lambda: _request([Decimal(1), Decimal(2)]))
    assert result.value == "4" and record["agree"] is False and "value" in record["differs"]


@needs_binary
def test_a_rust_refusal_is_the_answer_and_python_is_not_consulted(mode):
    mode("rust")

    def reference():
        raise AssertionError("python must not run in rust mode")

    operands, constraints = _request([Decimal(1), Decimal(2)])
    operands[1]["version_id"] = "another"
    with pytest.raises(Refusal) as refused:
        executor.run("sum", reference, lambda: (operands, constraints))
    assert refused.value.code == "unauthorized" and refused.value.is_limitation


@pytest.mark.parametrize("binary", [None, "/nonexistent/docketd", "/bin/true"])
def test_an_unavailable_core_refuses_in_rust_mode_and_is_only_recorded_in_shadow(mode, binary):
    reference = lambda: executor.Computed(value="3", unit=Unit())  # noqa: E731
    bound = lambda: _request([Decimal(1), Decimal(2)])  # noqa: E731
    mode("rust", binary)
    with pytest.raises(Refusal) as refused:
        executor.run("sum", reference, bound)
    assert refused.value.is_limitation
    mode("shadow", binary)
    result, record = executor.run("sum", reference, bound)
    assert result.value == "3" and record["rust_refusal"] == "executor_unavailable"


def test_python_mode_builds_no_request(mode):
    mode("python", None)

    def bound():
        raise AssertionError("no operands are built in python mode")

    result, record = executor.run("sum", lambda: executor.Computed(value="3"), bound)
    assert result.value == "3" and record is None
    assert asdict(Unit()) == {"currency": None, "scale": None, "measure": None, "percent": False}


def _part(value: str, unit: str | None, row: str, version: str = "v"):
    cell = Operand(role="value", row_id=row, column_id="c", column="Revenue", original=value, number=value, unit=unit,
                   locator={}, chunk_ids=())
    return OperationResult(
        plan=None, table={"table_id": f"t-{row}", "evidence_version_id": version}, operation="lookup", value=None, unit=unit,
        relation=None, rounded=None, row_ids=[row], row_labels={}, operands=[cell], verification="verified", notes=[],
        authorized=("v",))


@needs_binary
@pytest.mark.parametrize("kind", ["difference", "sum", "percent_change", "ratio", "compare"])
@pytest.mark.parametrize("units", [("GBP thousands", "GBP thousands"), ("GBP millions", "GBP thousands")])
def test_combined_figures_agree_with_scales_aligned(mode, kind, units):
    mode("shadow")
    combined = combine_results(kind, "how do they compare?", [_part("3", units[0], "a"), _part("1200", units[1], "b")])
    assert combined.execution["agree"] is True, combined.execution
    mode("rust")
    again = combine_results(kind, "how do they compare?", [_part("3", units[0], "a"), _part("1200", units[1], "b")])
    assert (again.value, again.shown) == (combined.value, combined.shown)


@needs_binary
def test_combining_a_figure_outside_the_authorized_versions_is_refused(mode):
    mode("rust")
    with pytest.raises(Refusal) as refused:
        combine_results("difference", "difference?", [_part("3", "GBP", "a"), _part("1", "GBP", "b", version="other")])
    assert refused.value.code == "unauthorized"
