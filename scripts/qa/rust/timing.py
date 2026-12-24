#!/usr/bin/env python3
"""Python reference against the Rust core on identical inputs, as the application calls them: the Rust time includes building the
request, JSON both ways and the pipe to `docketd execute` (a release build). No model, no store.

    PYTHONPATH=scripts/alpha:agent/python/src agent/python/.venv/bin/python scripts/qa/rust/timing.py
"""
import json, pathlib, statistics, sys, time
from decimal import Decimal, localcontext
from types import SimpleNamespace

ROOT = pathlib.Path(__file__).resolve().parents[3]

from docket.core.config import settings  # noqa: E402
from docket.intelligence.query import derivation  # noqa: E402
from docket.intelligence.query.citations import validate_citations  # noqa: E402
from docket.intelligence.tables import executor  # noqa: E402
from docket.intelligence.tables.engine import _aggregated  # noqa: E402
from docket.intelligence.tables.units import Number, Unit  # noqa: E402

BINARY = str(ROOT / "target/release/docketd")


def sum_case(n: int):
    numbers = [Number(Decimal(1000 + i * 7).scaleb(-2), Unit(currency="GBP", scale="thousands")) for i in range(n)]
    ids = [f"row{i}/units" for i in range(n)]

    def reference():
        return _aggregated("sum", ids, numbers)

    def bound():
        cells = [executor.operand(k, x.value, x.unit, version_id="v", entity=f"e{i}", measure="units",
                                  evidence=[{"id": f"chk_{i:060d}", "version_id": "v"}]) for i, (k, x) in enumerate(zip(ids, numbers))]
        return cells, {"authorized_versions": ["v"], "expected_operands": n, "same_version": True, "required_measures": ["units"]}

    def run():
        with localcontext() as exact:
            exact.prec = 60
            return executor.run("sum", reference, bound, precision=60)[0].value

    return run


def derive_case():
    values = [Decimal(v) for v in (1200, 850, 430, 95, 2210, 318, 77, 640)]
    args = dict(answer_lines=["Revenue 1,200, costs 850, other 430, 95, 2,210, 318, 77, 640.", "The total is 5,820."],
                passage_texts=["1200 850 430 95 2210 318 77 640"], question="What is the total?",
                supported=set(values), asked=set())
    return lambda: {k: v.record() for k, v in derivation.verify({Decimal(5820)}, **args).verified.items()}


def citation_case():
    chunks = [SimpleNamespace(chunk_id=f"c{i}", citation_label=f"[a.pdf #c{i}]", evidence_version_id="v") for i in range(20)]
    answer = "The figure is ten. [a.pdf #c3] It rose. [a.pdf #c7] " * 5
    return lambda: validate_citations(answer, chunks)


def measure(run, mode: str, repeats: int):
    settings.rust_execution, settings.rust_execution_bin = mode, BINARY
    result = run()
    times = []
    for _ in range(repeats):
        started = time.perf_counter()
        run()
        times.append((time.perf_counter() - started) * 1e6)
    times.sort()
    return result, statistics.median(times), times[int(len(times) * 0.95)]


def main() -> None:
    cases = [("sum of 3", sum_case(3), 2000), ("sum of 100", sum_case(100), 500), ("sum of 2,000", sum_case(2000), 100),
             ("derivation, 8 operands", derive_case(), 200), ("citations, 20 passages", citation_case(), 2000)]
    print(f"{'case':26}{'python p50':>12}{'p95':>10}{'rust p50':>12}{'p95':>10}  same result   (microseconds)")
    for name, run, repeats in cases:
        mine, p50, p95 = measure(run, "python", repeats)
        theirs, r50, r95 = measure(run, "rust", repeats)
        print(f"{name:26}{p50:12.0f}{p95:10.0f}{r50:12.0f}{r95:10.0f}  {mine == theirs}")
    starts = []
    for _ in range(20):
        executor._process.close()  # noqa: SLF001
        started = time.perf_counter()
        executor.ask({"task": "citations", "answer": "", "offered": [], "abstention_phrase": "x"})
        starts.append((time.perf_counter() - started) * 1e3)
    print(f"first request, starting the process: p50 {statistics.median(starts):.1f} ms over {len(starts)} starts")
    executor._process.close()  # noqa: SLF001


if __name__ == "__main__":
    main()
