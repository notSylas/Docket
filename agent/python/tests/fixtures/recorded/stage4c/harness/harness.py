"""WP-11 harness. Runs the real QueryService.ask over a scratch COPY of the independent evaluation's candidate library, with the
candidate flags. Only the table plan call is replaced (oracle plan or a deterministic mutation); every generation is blocked
unless the run explicitly allows one (the single real plan call of Stage C)."""
import json, os, pathlib, sys, time, traceback
from ctx import *

class GenerationBlocked(Exception): pass

class Gate:
    """Wraps the gateway. Embeddings pass; generation is refused after `allow` calls per question."""
    def __init__(self, real): self.real, self.allow, self.used, self.log = real, 0, 0, []
    def reset(self, allow): self.allow, self.used, self.log = allow, 0, []
    def __getattr__(self, name):
        a = getattr(self.real, name)
        if callable(a) and name.startswith(("generate", "chat", "complete")):
            def w(*x, **k):
                if self.used >= self.allow:
                    self.log.append((name, "BLOCKED"))
                    raise GenerationBlocked(name)
                self.used += 1; self.log.append((name, "allowed"))
                return a(*x, **k)
            return w
        return a

STATE = {"mode": "oracle", "plan": None, "target": None, "offered": [], "raw": None, "prompt_len": None}

def install():
    from docket.services.tables import query as Q
    orig = Q.TableQuery._plan_call
    def patched(self, question, candidates):
        STATE["offered"] = [c[1]["identity"]["file_name"] + ("#%d" % [t["id"] for t in c[1]["tables"]].index(c[2]["id"]) if len(c[1]["tables"]) > 1 else "") for c in candidates]
        if STATE["mode"] == "real":
            raw = orig(self, question, candidates); STATE["raw"] = raw; return raw
        plan = STATE["plan"]
        if plan is None: return json.dumps({"operation": "none"})
        def alias(spec):
            for n, c in enumerate(candidates, 1):
                name = c[1]["identity"]["file_name"]; idx = [t["id"] for t in c[1]["tables"]].index(c[2]["id"])
                if name == spec["file"] and idx == spec.get("table_index", 0): return f"T{n}"
            return None
        if plan.get("operation") == "combine":
            parts = []
            for p in plan["parts"]:
                a = alias(p)
                if a is None: STATE["not_offered"] = p["file"]; return json.dumps({"operation": "none"})
                parts.append({**{k: v for k, v in p.items() if k not in ("file", "table_index")}, "table": a})
            return json.dumps({**{k: v for k, v in plan.items() if k != "parts"}, "parts": parts})
        a = alias(plan)
        if a is None: STATE["not_offered"] = plan["file"]; return json.dumps({"operation": "none"})
        return json.dumps({**{k: v for k, v in plan.items() if k not in ("file", "table_index")}, "table": a})
    Q.TableQuery._plan_call = patched

_boot = {}
def boot():
    if _boot: return _boot
    os.environ.setdefault("ALPHA_GEN_LOG", str(pathlib.Path.home() / "Desktop/Rajdeep_Dev/Docket/research/ledgers/docket-generations.jsonl"))
    os.environ.setdefault("ALPHA_GEN_CAP", "90")
    setup(); import ledger; ledger.install()
    from docket.interfaces.cli.context import AppContext
    from docket.services.query.service import QueryService
    from docket.services.query.scope import QueryScope
    ctx = AppContext(); assert str(ctx.settings.data_dir).startswith(str(LIB))
    gate = Gate(ctx.gateway)
    svc = QueryService(engine=ctx.engine, table=ctx.vector_writer.table, gateway=gate, resolver=ctx.resolver, settings=ctx.settings, manifest_guard=ctx.index_manifest_guard)
    scope = QueryScope.for_folder(DOCS, label="authorized-docs")
    install(); _boot.update(ctx=ctx, gate=gate, svc=svc, scope=scope); return _boot

def ask(qid, *, mode="oracle", plan=None, question=None, allow=0):
    b = boot(); gate, svc, scope = b["gate"], b["svc"], b["scope"]
    STATE.update(mode=mode, plan=plan, offered=[], raw=None); STATE.pop("not_offered", None)
    gate.reset(allow); q = question or QUESTIONS[qid]["question"]; t = time.time()
    rec = {"id": qid, "question": q, "mode": mode}
    try:
        from docket.services import outcome as _outcome
        res = svc.ask(q, scope=scope)
        tq = res.table_query or {}
        rec.update(answer=res.answer, abstained=res.abstained, route=res.mode, citations=[(c.source_display_name, c.chunk_id[:12]) for c in res.citations],
                   table_status=tq.get("status"), refusal=tq.get("refusal"), normalized=tq.get("normalized"), plan_after=tq.get("plan"), plan_raw=tq.get("plan_raw"),
                   value=tq.get("value"), shown=tq.get("shown"), unit=tq.get("unit"), operation=tq.get("operation"), contract=tq.get("contract"),
                   operands=[ (o.get("role"), o.get("value") or o.get("number"), (o.get("locator") or {}) ) for o in (tq.get("operands") or [])][:8],
                   answer_outcome=_outcome.classify(res).value, answer_checks=getattr(res,'answer_checks',None), unmet=_outcome.requirement_kinds(res), warnings=list(getattr(res,'validation_warnings',[]) or []), ambiguity=getattr(res,'ambiguity',None), abstention_reason=str(getattr(res,'abstention_reason',None)), table_answer_status=tq.get('answer_status'), requirements=tq.get('requirements'),
                   unified=(getattr(res, "unified", None) or {}).get("route") if isinstance(getattr(res, "unified", None), dict) else None)
    except GenerationBlocked as e: rec.update(blocked_generation=str(e), note="the text path needed a generation")
    except Exception as e: rec.update(error=f"{type(e).__name__}: {e}"[:300], tb=traceback.format_exc()[-600:])
    rec.update(offered=STATE["offered"], not_offered=STATE.get("not_offered"), raw_plan=STATE["raw"], gates=list(gate.log), seconds=round(time.time() - t, 1))
    return rec
