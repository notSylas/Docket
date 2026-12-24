"""Trace the table path on the SCRATCH library (a copy), in process, with production defaults.
  table_trace.py OUT.json ID [ID ...]      real planner; every document-model call is counted against the ledger (cap 60)
The text-answer generation that may follow a table fallback is never sent (it is not what is under test)."""
import json, os, pathlib, shutil, sys, traceback

ROOT = pathlib.Path(__file__).resolve().parents[1]
REPO = ROOT.parent
LIB = ROOT / os.environ.get("TRACE_LIB", "data/trace-lib")
CASES = ROOT / os.environ.get("TRACE_CASES", "data/parity/cases.json")
LEDGER = ROOT / "results/sprint_ledger.json"
for k in [k for k in os.environ if k.startswith("DOCKET_")]:
    del os.environ[k]
os.environ.update(DOCKET_DATA_DIR=str(LIB), DOCKET_NO_HISTORY="1", HF_HUB_OFFLINE="1")
os.environ.update({f"DOCKET_{f}": "true" for f in os.environ.get("TRACE_FLAGS", "").split(",") if f})
sys.path.insert(0, str(REPO / "agent/python/src"))


class Stop(Exception):
    pass


def spend(label):
    data = json.loads(LEDGER.read_text()) if LEDGER.exists() else {"cap": 120, "log": []}
    if len(data["log"]) >= data["cap"]:
        raise SystemExit("model-call budget used up")
    data["log"].append(label)
    LEDGER.write_text(json.dumps(data, indent=1))


class Recorder:
    def __init__(self, real, label):
        self.real, self.label, self.calls = real, label, []

    def __getattr__(self, name):
        return getattr(self.real, name)

    def generate(self, *, system, prompt, **opts):
        from docket.prompts.query import TABLE_PLAN_SYSTEM_PROMPT
        kind = "planner" if system.startswith(TABLE_PLAN_SYSTEM_PROMPT[:60]) else "rewrite" if "rewrite" in system[:200].lower() else "text"
        if kind == "text" and not os.environ.get("TRACE_TEXT"):
            self.calls.append({"kind": "text, not sent"})
            raise Stop()
        spend(f"{self.label}:{kind}")
        raw = self.real.generate(system=system, prompt=prompt, **opts)
        self.calls.append({"kind": kind, "prompt": prompt, "raw": raw})
        return raw

    def generate_stream(self, **kw):
        raise Stop()


def service():
    if not LIB.exists():
        shutil.copytree(ROOT / "data/scratch-library", LIB)
    from docket.interfaces.cli.context import AppContext
    from docket.intelligence.query.service import QueryService
    ctx = AppContext()
    assert str(ctx.settings.data_dir).startswith(str(ROOT)), ctx.settings.data_dir
    return QueryService(engine=ctx.engine, table=ctx.vector_writer.table, gateway=ctx.gateway, resolver=ctx.resolver,
                        settings=ctx.settings, manifest_guard=ctx.index_manifest_guard)


def history(case):
    h = case.get("history") or []
    if h and isinstance(h[0], dict) and "role" in h[0]:
        h = [{"question": a["content"], "answer": b["content"]} for a, b in zip(h[::2], h[1::2])]
    return [x if isinstance(x, dict) else {"question": x[0], "answer": x[1]} for x in h]


def main():
    out, ids = pathlib.Path(sys.argv[1]), sys.argv[2:]
    from docket.intelligence.tables import errors, query as tq
    svc = service()
    real = svc._gateway
    raised, offered = [], []
    init, cands = errors.Refusal.__init__, tq.TableQuery.candidates

    def spy_init(self, *a, **k):
        init(self, *a, **k)
        f = [x for x in traceback.extract_stack()[:-1] if "intelligence/tables" in x.filename]
        if f:
            raised.append({"code": self.code, "message": self.message[:300], "at": f"{pathlib.Path(f[-1].filename).name}:{f[-1].lineno} {f[-1].name}"})

    def spy_cands(self, records, *a, **k):
        got = cands(self, records, *a, **k)
        offered.append([{"alias": f"T{n}", "file": r["identity"]["file_name"], "sheet": t.get("sheet"), "columns": [c["name"] for c in t["columns"]],
                         "rows": len(t["rows"])} for n, (_v, r, t) in enumerate(got, 1)])
        return got

    errors.Refusal.__init__, tq.TableQuery.candidates = spy_init, spy_cands
    cases = {c["id"]: c for c in json.loads(CASES.read_text())}
    rows = json.loads(out.read_text()) if out.exists() else {}
    for i in ids:
        case, gw = cases[i], Recorder(real, i)
        svc._gateway = gw
        raised.clear(), offered.clear()
        r = {"id": i, "question": case["question"], "history": history(case), "must_contain": case["must_contain"], "docs": case["source_documents"]}
        try:
            from docket.intelligence.query.conversation import ConversationTurn
            res = svc.ask(case["question"], history=[ConversationTurn(**h) for h in r["history"]] or None)
            r.update(answer=res.answer, abstained=res.abstained, table_query=res.table_query)
        except Stop:
            r.update(answer=None, stopped="fell back to the text answer (not generated)")
        except Exception as e:
            r.update(error=f"{type(e).__name__}: {e}"[:300])
        r.update(calls=gw.calls, refusals=list(raised), offered=offered[-1] if offered else [])
        rows[i] = r
        out.write_text(json.dumps(rows, indent=1, default=str))
        plan = next((c["raw"] for c in gw.calls if c["kind"] == "planner"), None)
        print(i, "|", " ".join((plan or "no planner call").split())[:260], "|", raised[-1:] and f"{raised[-1]['code']} {raised[-1]['at']}: {raised[-1]['message'][:120]}", r.get("error", ""), flush=True)


if __name__ == "__main__":
    main()
