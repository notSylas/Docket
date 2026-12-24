"""Planner observability on the production query pathway (scratch library only; traces are local and never committed).

  PY -I planner_trace.py LIB OUT_DIR [--ids a,b] [--variant A|B|C] [--final]

Runs `QueryService.ask` in process with the real model behind a recording gateway that:
  * records every PLANNER call: system prompt, full prompt, options (including the exact JSON schema sent to Ollama), the raw reply;
  * counts every real generation against the shared ledger (/tmp/gen_ledger.json) and refuses past the cap;
  * does not send the fallback TEXT-path generation (a table question's planner call is what is under test).
Also records: selected documents and tables (the production `candidates()` return), validation decisions (`check_plan`),
the parsed plan, the executed operands, the final answer and citations.

Variants (the controlled comparison): A = production evidence; B = production evidence plus the oracle-verified required tables
(complete evidence); C = B with source-bound candidate presentation (see `TableQuery(presentation=...)`).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / "evals" / "dqc1"))
LEDGER = Path("/tmp/gen_ledger.json")

import devsetup  # noqa: E402
import oracle_spec as S  # noqa: E402
from oracle_replay import materialize, ScriptedGateway, StageRecorder, build_table_query  # noqa: E402


class Stop(Exception):
    pass


class BudgetExceeded(Exception):
    pass


def ledger_spend(label: str, final: bool) -> int:
    data = json.loads(LEDGER.read_text())
    limit = data["cap"] if final else data["cap"] - data["reserve_final"]
    if data["used"] + 1 > limit:
        raise BudgetExceeded(f"{data['used']} used, limit {limit} ({'final' if final else 'investigation'})")
    data["used"] += 1
    data["log"].append({"t": round(time.time()), "label": label, "final": final})
    LEDGER.write_text(json.dumps(data))
    return data["used"]


class Recorder:
    def __init__(self, real, marker, label, final):
        self._real, self._marker, self._label, self._final = real, marker, label, final
        self.calls: list[dict] = []

    def __getattr__(self, name):
        return getattr(self._real, name)

    def generate(self, *, system, prompt, **opts):
        planner = system.startswith(self._marker)
        entry = {"kind": "planner" if planner else "text", "system": system, "prompt": prompt, "opts": opts}
        self.calls.append(entry)
        if not planner:
            raise Stop()
        ledger_spend(self._label, self._final)
        t = time.perf_counter()
        raw = self._real.generate(system=system, prompt=prompt, **opts)
        entry.update(raw=raw, seconds=round(time.perf_counter() - t, 2))
        return raw

    def generate_stream(self, *, system, prompt, **opts):
        self.calls.append({"kind": "text", "system": system, "prompt": prompt, "opts": opts})
        raise Stop()
        yield  # pragma: no cover


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("lib")
    ap.add_argument("out")
    ap.add_argument("--ids", default="")
    ap.add_argument("--variant", default="A", choices=["A", "B", "C"])
    ap.add_argument("--final", action="store_true")
    a = ap.parse_args()
    out_dir = Path(a.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    harness = devsetup.setup(a.lib)
    spec = {q["id"]: q for q in json.loads((REPO / "evals/dqc1/spec.json").read_text())["questions"]}
    table_ids = [i for i in ("m04 m10 p05 p15 p11 p08 p16 p07 s12 s05 s16 s09 s13 s07 x04 x08 x17 x16 x12 x07".split())]
    ids = [i for i in a.ids.split(",") if i] or table_ids
    ctx, counter = harness.make_context()
    svc = harness.build_services(ctx, ["dqc1"])["dqc1"]
    from docket.prompts.query import TABLE_PLAN_SYSTEM_PROMPT
    from docket.intelligence.query.signals import load_eligible_versions
    from docket.intelligence.tables import query as tq_module

    real = svc._gateway
    allowed_all = [v.version_id for v in load_eligible_versions(svc._engine)]
    g, rec = ScriptedGateway(), StageRecorder()
    _tq, eng = build_table_query(svc, g, rec, tq_module)
    records = eng.records(set(allowed_all))

    cands_seen: list = []
    checks: list = []
    orig_cands = tq_module.TableQuery.candidates
    orig_check = tq_module.check_plan
    state = {"qid": None}

    def required_tables(qid):
        found = []
        for run in S.SPEC.get(qid, {}).get("runs", []):
            if S.STRICT.get(qid, {}).get("roles", {}).get(run["label"]) == "probe":
                continue
            order: list = []
            try:
                materialize(run["plan"], records, order)
            except Exception:  # noqa: BLE001
                continue
            for v, r, t in order:
                if t["id"] not in [x[2]["id"] for x in found]:
                    found.append((v, r, t))
        return found

    def candidates_spy(self, *args, **kwargs):
        out = list(orig_cands(self, *args, **kwargs))
        if a.variant in ("B", "C"):
            need = [x for x in required_tables(state["qid"]) if x[2]["id"] not in {t["id"] for _v, _r, t in out}]
            if need:  # complete verified evidence: the required tables replace the lowest-ranked non-required candidates
                keep_ids = {x[2]["id"] for x in required_tables(state["qid"])}
                droppable = [i for i in range(len(out) - 1, -1, -1) if out[i][2]["id"] not in keep_ids]
                for item in need:
                    if len(out) < self._max_tables:
                        out.append(item)
                    elif droppable:
                        out[droppable.pop(0)] = item
        cands_seen.append(out)
        return out

    def check_spy(*args, **kwargs):
        try:
            res = orig_check(*args, **kwargs)
            checks.append({"decision": "accepted"})
            return res
        except Exception as exc:  # noqa: BLE001
            checks.append({"decision": "refused", "code": getattr(exc, "code", type(exc).__name__), "message": str(getattr(exc, "message", exc))[:300]})
            raise
    tq_module.TableQuery.candidates = candidates_spy
    tq_module.check_plan = check_spy
    if a.variant == "C":
        tq_module.PRESENTATION_OVERRIDE = "source_bound"

    summary = []
    try:
        for qid in ids:
            item = spec[qid]
            state["qid"] = qid
            cands_seen.clear()
            checks.clear()
            gw = Recorder(real, TABLE_PLAN_SYSTEM_PROMPT[:40], f"{a.variant}:{qid}", a.final)
            svc._gateway = gw
            trace = {"id": qid, "variant": a.variant, "question": item["question"], "docs": item["docs"]}
            t0 = time.perf_counter()
            try:
                res = svc.ask(item["question"])
                trace["answer"] = res.answer
                trace["abstained"] = res.abstained
                trace["citations"] = [{"label": c.citation_label, "doc": c.source_display_name} for c in res.citations]
                trace["table_query"] = res.table_query
            except Stop:
                trace["answer"] = None
                trace["stopped"] = "the table path did not answer; the fallback text generation was not sent"
            except BudgetExceeded as exc:
                trace["budget"] = str(exc)
                (out_dir / f"{qid}.{a.variant}.json").write_text(json.dumps(trace, indent=1, default=str))
                print("BUDGET", exc)
                break
            finally:
                svc._gateway = real
            trace["seconds"] = round(time.perf_counter() - t0, 2)
            offered = cands_seen[-1] if cands_seen else []
            trace["offered"] = [{"alias": f"T{n}", "document": r["identity"]["file_name"], "table_id": t["id"], "sheet": t.get("sheet"),
                                 "rows": len(t["rows"]), "columns": [c["name"] for c in t["columns"]][:60]} for n, (_v, r, t) in enumerate(offered, 1)]
            planner = [c for c in gw.calls if c["kind"] == "planner"]
            trace["planner_calls"] = [{"system_sha": hashlib.sha256(c["system"].encode()).hexdigest()[:12], "prompt": c["prompt"],
                                       "schema": (c["opts"] or {}).get("format"), "options": {k: v for k, v in (c["opts"] or {}).items() if k != "format"},
                                       "raw": c.get("raw"), "seconds": c.get("seconds")} for c in planner]
            trace["validation"] = list(checks)
            (out_dir / f"{qid}.{a.variant}.json").write_text(json.dumps(trace, indent=1, default=str))
            tq = trace.get("table_query") or {}
            summary.append({"id": qid, "planner_calls": len(planner), "status": tq.get("status"), "refusal": (tq.get("refusal") or {}).get("code"),
                            "offered": len(offered), "seconds": trace["seconds"]})
            print(qid, "calls", len(planner), tq.get("status"), (tq.get("refusal") or {}).get("code"), json.loads(LEDGER.read_text())["used"], flush=True)
    finally:
        tq_module.TableQuery.candidates = orig_cands
        tq_module.check_plan = orig_check
    (out_dir / f"summary.{a.variant}.json").write_text(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
