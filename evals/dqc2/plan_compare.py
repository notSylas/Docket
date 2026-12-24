"""Compare each GENERATED planner program (raw model reply, not a refusal message) with the verified oracle program.

  PY -I plan_compare.py LIB TRACE_DIR VARIANT OUT.json

Per question: does the generated program equal an oracle program, and if not, which of these differ:
  composition (combine vs single, combine kind, number of parts), table, operation, entity (a different row label),
  row (the same label under another section path), period (a different value of a period-like column), filter (another
  column or value used to select rows), measure (the requested value column(s)).
Only the structure the engine executes is compared (alias T<n> is mapped to the stored table id on both sides).
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / "evals" / "dqc1"))

PERIOD = re.compile(r"\b(year|period|date|month|fy|fiscal|quarter|time)\b", re.I)


def fold(x) -> str:
    text = " ".join(str(x).replace("–", "-").replace("—", "-").split()).casefold().strip(" :")
    return text[:-2] if re.fullmatch(r"-?\d+\.0", text) else text


ARITH = {"difference", "ratio", "percent_of", "compare", "sum", "average", "min", "max", "row_sum", "row_average", "row_min", "row_max", "count"}


def _side(plan: dict, ids: dict, flt_key="filters") -> dict:
    table = plan.get("table")
    flt = {}
    for f in plan.get(flt_key) or []:
        values = f.get("values") if f.get("op") == "in" else [f.get("value")]
        flt.setdefault(fold(f.get("column", "")), set()).update(fold(v) for v in (values or []) if v is not None)
    return {"table": ids.get(str(table), str(table)) if not isinstance(table, dict) else None, "filters": flt}


def targets(plan, ids: dict):
    """(arithmetic, targets): arithmetic = the set of calculations asked for; each target = (table, filters, measure column)."""
    arith: set[str] = set()
    out: list[dict] = []

    def walk(p):
        if not isinstance(p, dict):
            return
        op = p.get("operation")
        if op == "combine":
            if p.get("combine") != "report":  # a report only shows several figures; it calculates nothing
                arith.add(str(p.get("combine")))
            for q in p.get("parts") or []:
                walk(q)
            return
        if op in ARITH:
            arith.add(op)
        if op in ("difference", "compare") and isinstance(p.get("left"), dict):  # pairwise: two sides of one table
            for side in ("left", "right"):
                base = _side(p, ids, flt_key="__none__")
                sd = p[side]
                base["filters"] = _side(sd, ids)["filters"]
                out.append({**base, "measure": fold(sd.get("column", ""))})
            return
        base = _side(p, ids)
        cols = [fold(c) for c in (p.get("columns") or [])] + ([fold(p["column"])] if p.get("column") else [])
        for c in cols or [""]:
            out.append({**base, "measure": c})
    walk(plan)
    return arith, out


def classify(gen, oracle, label_columns: set[str]) -> dict:
    kinds: dict[str, list[str]] = {}

    def add(kind, detail):
        kinds.setdefault(kind, []).append(detail)
    garith, gt = gen
    oarith, ot = oracle
    if not gt:
        add("operation", "the planner returned no operation")
        return kinds
    if garith != oarith:
        add("operation", f"calculation {sorted(garith)} instead of {sorted(oarith)}")
    gtables, otables = {t["table"] for t in gt}, {t["table"] for t in ot}
    if gtables != otables:
        add("table", f"tables {sorted(map(str, gtables))} instead of {sorted(map(str, otables))}")
        if len(gtables) != len(otables):
            add("composition", f"{len(gtables)} table(s) used; the question needs {len(otables)}")
    for table in gtables & otables:
        g = [t for t in gt if t["table"] == table]
        o = [t for t in ot if t["table"] == table]
        gm, om = {t["measure"] for t in g}, {t["measure"] for t in o}
        if gm != om:
            add("measure", f"{sorted(gm)} instead of {sorted(om)}")
        gf = {}
        of = {}
        for t in g:
            for c, v in t["filters"].items():
                gf.setdefault(c, set()).update(v)
        for t in o:
            for c, v in t["filters"].items():
                of.setdefault(c, set()).update(v)
        for col in set(gf) | set(of):
            if col not in of:
                add("filter", f"extra filter on {col!r}")
            elif col not in gf:
                add("filter", f"missing filter on {col!r}")
            elif gf[col] != of[col]:
                last = lambda s: {fold(v.split(" / ")[-1]) for v in s}  # noqa: E731
                if PERIOD.search(col) and col not in label_columns:
                    add("period", f"{col!r}: {sorted(gf[col])[:3]} instead of {sorted(of[col])[:3]}")
                elif last(gf[col]) == last(of[col]):
                    add("row", f"{col!r}: path differs: {sorted(gf[col])[:2]} instead of {sorted(of[col])[:2]}")
                else:
                    add("entity", f"{col!r}: {sorted(gf[col])[:3]} instead of {sorted(of[col])[:3]}")
    return kinds


def main():
    lib, trace_dir, variant, out = sys.argv[1:5]
    import devsetup
    import oracle_spec as S
    from oracle_replay import materialize, build_table_query, ScriptedGateway, StageRecorder
    harness = devsetup.setup(lib)
    ctx, _ = harness.make_context()
    svc = harness.build_services(ctx, ["dqc1"])["dqc1"]
    from docket.intelligence.query.signals import load_eligible_versions
    from docket.intelligence.tables import query as tqm
    al = [v.version_id for v in load_eligible_versions(svc._engine)]
    _tq, eng = build_table_query(svc, ScriptedGateway(), StageRecorder(), tqm)
    records = eng.records(set(al))
    rows = []
    for path in sorted(p for p in Path(trace_dir).glob(f"*.{variant}.json") if not p.name.startswith("summary")):
        t = json.loads(path.read_text())
        qid = t["id"]
        aliases = {o["alias"]: o["table_id"] for o in t.get("offered", [])}
        raw = (t.get("planner_calls") or [{}])[0].get("raw")
        try:
            gen_plan = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            gen_plan = None
        gen = targets(gen_plan, aliases) if gen_plan else (set(), [])
        tq = t.get("table_query") or {}
        label_cols = set()
        best = None
        for run in S.SPEC.get(qid, {}).get("runs", []):
            order: list = []
            try:
                plan = materialize(run["plan"], records, order)
            except Exception:  # noqa: BLE001
                continue
            ids = {f"T{n}": tb["id"] for n, (_v, _r, tb) in enumerate(order, 1)}
            for _v, _r, tb in order:
                label_cols |= {fold(c["name"]) for c in tb["columns"][:2]}
            ok = targets(plan, ids)
            kinds = classify(gen, ok, label_cols)
            score = sum(len(v) for v in kinds.values())
            if best is None or score < best[0]:
                best = (score, run["label"], kinds)
        score, label, kinds = best if best else (None, None, {"table": ["no oracle program"]})
        validation = (t.get("validation") or [{}])[-1].get("decision")
        rows.append({"id": qid, "variant": variant, "offered_required": None, "gen_plan_raw": gen_plan, "matches_oracle": score == 0,
                     "closest_oracle_run": label, "difference_classes": sorted(kinds), "differences": kinds,
                     "validation": validation, "status": tq.get("status"), "refusal": (tq.get("refusal") or {}).get("code"),
                     "answered": bool(t.get("answer")) and not t.get("abstained")})
    Path(out).write_text(json.dumps(rows, indent=1, default=str))
    from collections import Counter
    c = Counter(k for r in rows for k in r["difference_classes"])
    print(len(rows), "programs;", sum(r["matches_oracle"] for r in rows), "equal an oracle program;", dict(c))


if __name__ == "__main__":
    main()
