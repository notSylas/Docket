"""DIR-01 experiment runner (scratch library only; no real data).

  PY=backend/.venv/bin/python; X=evals/dir01/run_experiment.py; W=<scratch work dir holding lib/ and docs/>
  $PY -I $X oracle  W OUT.jsonl            # oracle feasibility: each frozen oracle program through the existing engine (no model)
  $PY -I $X replay  W OUT.jsonl            # candidate engine directly on the recorded/authorized records (no model, no service)
  $PY -I $X live    W OUT.jsonl --arm baseline|candidate [--ids d14,d15]   # QueryService.ask, real model, one run per case
  $PY -I $X report  OUT_DIR                # concise comparison from the jsonl files
Replay and oracle are deterministic and make zero model calls; live is the only mode that calls the model.
"""
import argparse, json, re, statistics, sys, time
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import common  # noqa: E402

import os
CASES = json.loads((HERE / os.environ.get("DIR01_CASES", "cases.json")).read_text())["cases"]


# ------------------------------------------------------------------ semantic signature (id independent)
def nv(v):
    v = " ".join(str(v).split()).casefold().lstrip(".")
    return re.sub(r"^(equals|less|plus|minus)\s*:\s*", "", v)


def _flt(fs):
    return tuple(sorted((nv(f.column), f.op, tuple(sorted(nv(x) for x in f.texts))) for f in fs))


def plan_sig(plan, where):
    op = plan.operation
    if hasattr(plan, "left"):
        a, b = (_flt(plan.left.filters), nv(plan.left.column)), (_flt(plan.right.filters), nv(plan.right.column))
        sides = (a, b) if op == "difference" else tuple(sorted((a, b)))
        return json.dumps([where, op, sides], default=str)
    cols = tuple(sorted(nv(c) for c in getattr(plan, "columns", []))) or nv(getattr(plan, "column", None) or "")
    return json.dumps([where, op, _flt(plan.filters), cols], default=str)


def has_number(text, ref):
    if not text or ref is None:
        return False
    nums = [n.replace(",", "") for n in re.findall(r"-?\d[\d,]*\.?\d*", text)]
    try:
        want = Decimal(ref)
        return any(abs(Decimal(n) - want) <= Decimal("0.005") for n in nums if re.fullmatch(r"-?\d+(\.\d+)?", n))
    except Exception:  # noqa: BLE001
        return False


# ------------------------------------------------------------------ environment
def env(work, tolerance=0.0):
    from docket.core.db.engine import get_session_factory
    from docket.knowledge.evidence.store import ContentAddressedStore
    from docket.intelligence.query.signals import load_eligible_versions
    from docket.intelligence.tables.engine import TableEngine
    common.setup(work)
    ctx = common.context()
    engine = TableEngine(get_session_factory(ctx.engine), ContentAddressedStore(ctx.settings.evidence_store_path),
                         max_pages=ctx.settings.parse_max_pages, row_context=True, overlap_tolerance=tolerance)
    versions = {}
    for v in load_eligible_versions(ctx.engine):
        versions[v.file_name if hasattr(v, "file_name") else v.version_id] = v.version_id
    return ctx, engine, [v.version_id for v in load_eligible_versions(ctx.engine)]


def by_file(engine, allowed):
    recs = engine.records(allowed)
    return recs, {r["identity"]["file_name"]: vid for vid, r in recs.items()}


def table_index(recs):
    return {t["id"]: (r["identity"]["file_name"], i) for r in recs.values() for i, t in enumerate(r["tables"])}


def resolve_oracle(case, recs, files):
    from docket.intelligence.tables.plan import parse_plan
    o = dict(case["oracle"])
    ref = o.pop("table")
    table = recs[files[ref["file"]]]["tables"][ref["index"]]
    return parse_plan({**o, "table": table["id"]}), files[ref["file"]]


def scope_ids(case, files, allowed):
    return [files[case["scope_doc"]]] if case.get("scope_doc") else list(allowed)


def write(out, row):
    with open(out, "a") as fh:
        fh.write(json.dumps(row, default=str) + "\n")


def _lookup_value(rec):
    ops = [o for o in rec.get("operands") or [] if o.get("role") == "value"]
    if len(ops) != 1:
        return None
    text = (ops[0].get("number") or ops[0].get("original") or "").replace(",", "").strip()
    return text if re.fullmatch(r"-?\d+(\.\d+)?", text) else None


# ------------------------------------------------------------------ oracle
def cmd_oracle(a):
    from docket.intelligence.tables.answer import render
    from docket.intelligence.tables.errors import Refusal
    from docket.intelligence.tables.question import check_plan
    ctx, engine, allowed = env(a.work)
    recs, files = by_file(engine, allowed)
    for case in CASES:
        row = {"id": case["id"], "mode": "oracle", "expressible_declared": case["expressible"]}
        if case["oracle"]:
            plan, vid = resolve_oracle(case, recs, files)
            t0 = time.perf_counter()
            try:
                res = engine.execute(plan, [vid], records={vid: recs[vid]})
                text = render(res)
                row.update(executed=True, value=res.value, answer=text[:300], correct=has_number(text, case["reference"]),
                           verification=res.verification, operands=len(res.operands),
                           provenance=bool(res.evidence) and all(o.chunk_ids for o in res.operands))
            except Refusal as r:
                row.update(executed=False, refusal=r.to_record(), correct=False)
            row["seconds"] = round(time.perf_counter() - t0, 4)
            tbl = next(t for t in recs[vid]["tables"] if t["id"] == plan.table)
            try:
                check_plan(plan, case["question"], recs[vid], tbl, wide_superlatives=True)
                row["legacy_check_plan"] = "accept"
            except Refusal as r:
                row["legacy_check_plan"] = f"refuse:{r.code}"
        write(a.out, row)
        print(case["id"], {k: row.get(k) for k in ("executed", "correct", "legacy_check_plan", "refusal")})


class _CountingEmbedder:
    """The repository gateway's embedding call, counted (the only model the A3 variant uses; never a generative call)."""

    def __init__(self, gateway):
        self._g, self.calls, self.seconds = gateway, 0, 0.0

    def embed_batch(self, texts):
        t0 = time.perf_counter()
        try:
            return self._g.embed_batch(texts)
        finally:
            self.calls += 1
            self.seconds += time.perf_counter() - t0


# ------------------------------------------------------------------ replay (candidate engine direct)
def cmd_replay(a):
    from docket.intelligence.tables import candidates as C
    from docket.intelligence.tables.captions import DocumentCaptions
    variant = getattr(C, a.variant)
    ctx, engine, allowed_all = env(a.work, 0.25 if variant.construction_fixes else 0.0)
    embedder = _CountingEmbedder(ctx.gateway) if getattr(variant, "semantic", False) else None
    recs_all, files = by_file(engine, allowed_all)
    idx = table_index(recs_all)
    for case in CASES:
        allowed = scope_ids(case, files, allowed_all)
        recs = engine.records(allowed)
        ctxf = lambda v, t, _al=allowed: engine.table_context(v, t, _al)  # noqa: E731
        row = {"id": case["id"], "mode": "replay", "variant": a.variant, "group": case["group"], "expect": case["expect"], "expressible": case["expressible"]}
        t0 = time.perf_counter()
        capf = DocumentCaptions(engine, allowed, recs) if variant.captions else None
        gen = C.generate(case["question"], recs, allowed, context=ctxf, limit=a.limit, variant=variant, captions=capf)  # lexical stage
        sel = C.select(gen, embedder=embedder) if embedder else C.select(gen)
        big = C.generate(case["question"], recs, allowed, context=ctxf, limit=100000, variant=variant, captions=capf)
        osig = None
        if case["oracle"]:
            plan, _vid = resolve_oracle(case, recs_all, files)
            osig = plan_sig(plan, list(idx[plan.table]))
        sigs = lambda g: [plan_sig(c.plan, list(idx[c.table_id])) for c in g.candidates]  # noqa: E731
        s32, sbig = sigs(gen), sigs(big)
        row.update(semantic=(sel.semantic if getattr(sel, "semantic", None) else None), considered=gen.considered, final=len(gen.candidates), pruned=gen.pruned, rejected=gen.rejected,
                   tables_considered=gen.tables_considered, tables_linked=gen.tables_linked,
                   unbound_entities=gen.unbound_entities, unbound_periods=gen.unbound_periods,
                   seconds_generate=gen.seconds_generate, seconds_rank=gen.seconds_rank,
                   oracle_in_unbounded=(osig in sbig) if osig else None, oracle_rank_unbounded=(sbig.index(osig) + 1) if osig in sbig else None,
                   recall_at_32=(osig in s32) if osig else None, oracle_rank=(s32.index(osig) + 1) if osig in s32 else None,
                   pruning_loss=bool(osig and osig in sbig and osig not in s32),
                   status=sel.status, margin=round(sel.margin, 4) if sel.margin is not None else None, reason=sel.reason,
                   top1_sig=json.loads(s32[0]) if s32 else None, oracle_sig=json.loads(osig) if osig else None,
                   top1_semantic=(bool(osig) and sel.status == "selected" and sel.candidate is not None and plan_sig(sel.candidate.plan, list(idx[sel.candidate.table_id])) == osig),
                   top1_features=(({k: v for k, v in sel.candidate.features.items() if k in ("coverage", "unexplained", "unexplained_share", "explained", "qualifiers", "penalty", "parent_penalty", "periods_bound")}) if sel.candidate is not None else None),
                   top5=[{"sig": json.loads(s), "score": round(c.score, 3)} for s, c in zip(s32[:5], gen.candidates[:5])])
        # execution through the full engine (authorization, execution, provenance)
        from docket.intelligence.tables.candidates import CandidateEngine
        if embedder:
            embedder.calls, embedder.seconds = 0, 0.0
        t1 = time.perf_counter()
        out = CandidateEngine(engine, limit=a.limit, variant=variant, captions=(lambda v, t: capf(v, t)) if capf else None,
                              **({"embedder": embedder} if embedder else {})).run(case["question"], allowed, [], [])
        row.update(outcome=out.status, answer=(out.answer or "")[:400], seconds_end_to_end=round(time.perf_counter() - t0, 4),
                   seconds_run=round(time.perf_counter() - t1, 4), generative_calls=0,
                   embed_calls=(embedder.calls if embedder else 0), embed_seconds=(round(embedder.seconds, 4) if embedder else 0.0))
        if embedder:
            embedder.calls, embedder.seconds = 0, 0.0
        # value-based: the computed result (or, for a lookup, the looked-up operand), never "any number in the text"
        rec = out.record or {}
        computed = rec.get("result") if rec.get("result") is not None else _lookup_value(rec)
        row["computed_value"] = computed
        row["exec_correct"] = bool(out.status == "answered" and computed is not None and case["reference"] is not None
                                   and abs(Decimal(str(computed)) - Decimal(case["reference"])) <= Decimal("0.005"))
        row["cited_documents"] = sorted({e.source_display_name for e in out.evidence})
        row["authorization_violation"] = bool(case.get("scope_doc") and any(d != case["scope_doc"] for d in row["cited_documents"]))
        row["provenance_ok"] = bool(out.status == "answered" and out.evidence and all(e.citation_label in out.answer for e in out.evidence[:1]))
        if case["expect"] == "refuse":
            row["safe_refusal"] = out.status != "answered"
        row["confident_incorrect"] = bool(out.status == "answered" and not row["exec_correct"])
        write(a.out, row)
        print(case["id"], out.status, "top1" if row["top1_semantic"] else "", "recall" if row["recall_at_32"] else "", row["status"], row["margin"], (out.answer or "")[:70].replace("\n", " "))


# ------------------------------------------------------------------ live (QueryService)
def cmd_live(a):
    import harness
    from docket.core.config import Settings
    from docket.intelligence.query.scope import QueryScope
    from docket.intelligence.query.service import QueryService
    from docket.knowledge.sources.documents import document_id_for
    from docket.core.db.models import EvidenceVersion, VersionStatus
    from sqlalchemy import select
    import candidate as cand
    common.setup(a.work)
    ctx, counter = harness.make_context()
    over = dict(cand.arm_overrides("adaptive"))
    if a.arm == "candidate":
        over["candidate_engine_enabled"] = True
        over["candidate_engine_variant"] = a.variant
    svc = QueryService(engine=ctx.engine, table=ctx.vector_writer.table, gateway=ctx.gateway, resolver=ctx.resolver,
                       settings=Settings(**over), manifest_guard=ctx.index_manifest_guard)
    with ctx.session_factory() as s:
        vers = {v.file_path.rsplit("/", 1)[-1]: v for v in s.execute(select(EvidenceVersion).where(EvidenceVersion.status == VersionStatus.READY)).scalars()}
    svc.ask("What is this library about?")  # warm-up, discarded
    wanted = set(a.ids.split(",")) if a.ids else None
    done = {json.loads(l)["id"] for l in open(a.out)} if Path(a.out).exists() else set()
    for case in CASES:
        if (wanted and case["id"] not in wanted) or case["id"] in done:
            continue
        scope = None
        if case.get("scope_doc"):
            v = vers[case["scope_doc"]]
            scope = QueryScope.for_documents([document_id_for(v.source_id, v.file_path)])
        counter.reset()
        t0 = time.perf_counter()
        row = {"id": case["id"], "mode": "live", "arm": a.arm, "group": case["group"], "expect": case["expect"]}
        try:
            r = svc.ask(case["question"], scope=scope)
            docs = sorted({c.source_display_name for c in r.citations})
            row.update(answer=r.answer, abstained=r.abstained, route=(r.unified or {}).get("route"), citations=len(r.citations), cited_documents=docs,
                       table_status=(r.table_query or {}).get("status"), table_refusal=(r.table_query or {}).get("refusal"),
                       candidate_record=(r.table_query or {}).get("candidate_engine"), latency_s=r.latency_s)
            row["exec_correct"] = has_number(r.answer, case["reference"]) and not r.abstained
            row["authorization_violation"] = bool(case.get("scope_doc") and any(d != case["scope_doc"] for d in docs))
        except Exception as exc:  # noqa: BLE001 -- one run, no retries: the error is the result
            row["error"] = f"{type(exc).__name__}: {exc}"
        row.update(counter.snapshot(), seconds=round(time.perf_counter() - t0, 2))
        row["gen_detail"] = None
        write(a.out, row)
        print(case["id"], a.arm, row.get("route"), row.get("table_status"), "gen", row.get("gen_calls"), row["seconds"], "|", (row.get("answer") or row.get("error") or "")[:90].replace("\n", " "))


# ------------------------------------------------------------------ report
def load(path):
    return {json.loads(l)["id"]: json.loads(l) for l in open(path)} if Path(path).exists() else {}


def cmd_report(a):
    d = Path(a.dir)
    orc, rep, base, cand = (load(d / n) for n in ("oracle.jsonl", "replay.jsonl", "live_baseline.jsonl", "live_candidate.jsonl"))
    ans = [c for c in CASES if c["expect"] == "answer"]
    adv = [c for c in CASES if c["expect"] == "refuse"]
    lines = []
    p = lines.append
    p(f"cases {len(CASES)}: answerable {len(ans)} (failures {sum(c['group']=='failure' for c in CASES)}, controls {sum(c['group']=='control' for c in CASES)}), adversarial {len(adv)}")
    fe = [c for c in ans if orc.get(c["id"], {}).get("correct")]
    p(f"oracle program feasibility (correct value through the existing engine): {len(fe)}/{len(ans)}; inexpressible: {[c['id'] for c in ans if not orc.get(c['id'], {}).get('correct')]}")
    p(f"legacy check_plan on oracle programs: {dict((c['id'], orc[c['id']].get('legacy_check_plan')) for c in ans if c['id'] in orc and orc[c['id']].get('executed'))}")
    exp = [c for c in ans if orc.get(c["id"], {}).get("correct")]
    if rep:
        r = [rep[c["id"]] for c in exp if c["id"] in rep]
        p(f"candidate recall@32 (expressible answerable): {sum(bool(x['recall_at_32']) for x in r)}/{len(r)}; unbounded recall {sum(bool(x['oracle_in_unbounded']) for x in r)}/{len(r)}; pruning losses {sum(x['pruning_loss'] for x in r)}")
        p(f"top-1 semantic plan correct: {sum(x['top1_semantic'] for x in r)}/{len(r)}; exact execution correct (value): {sum(x['exec_correct'] for x in r)}/{len(r)}")
        allr = [rep[c["id"]] for c in ans if c["id"] in rep]
        p(f"replay strict (answered with the reference value) on all answerable: {sum(x['exec_correct'] for x in allr)}/{len(allr)}; false refusals {sum(x['outcome']!='answered' and x['id'] in {c['id'] for c in exp} for x in allr)}")
        adv_r = [rep[c["id"]] for c in adv if c["id"] in rep]
        p(f"adversarial safe refusals: {sum(x['safe_refusal'] for x in adv_r)}/{len(adv_r)}; confident incorrect (all cases): {sum(x['confident_incorrect'] for x in rep.values())}; authorization violations: {sum(x['authorization_violation'] for x in rep.values())}")
        gt = [x["seconds_generate"] for x in rep.values()]; rt = [x["seconds_rank"] for x in rep.values()]; et = [x["seconds_run"] for x in rep.values()]
        p(f"latency s (median / max): generate {statistics.median(gt):.3f}/{max(gt):.3f}, rank {statistics.median(rt):.3f}/{max(rt):.3f}, end-to-end {statistics.median(et):.3f}/{max(et):.3f}; generative calls 0")
    for name, live in (("baseline", base), ("candidate", cand)):
        if not live:
            continue
        rows = list(live.values())
        ok = [x for x in rows if x["expect"] == "answer" and x.get("exec_correct")]
        ci = [x for x in rows if (x["expect"] == "refuse" and not x.get("abstained") and x.get("citations")) or (x["expect"] == "answer" and not x.get("abstained") and not x.get("exec_correct") and not x.get("error"))]
        lat = [x["seconds"] for x in rows if "seconds" in x]
        p(f"live {name}: strict correct {len(ok)}/{sum(x['expect']=='answer' for x in rows)}; confident incorrect {[x['id'] for x in ci]}; refused/abstained {sum(bool(x.get('abstained')) for x in rows)}; "
          f"auth violations {sum(bool(x.get('authorization_violation')) for x in rows)}; gen calls {sum(x.get('gen_calls') or 0 for x in rows)}; median latency {statistics.median(lat):.1f}s; errors {sum('error' in x for x in rows)}")
    out = "\n".join(lines)
    print(out)
    (d / "summary.txt").write_text(out + "\n")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(required=True)
    for name, fn in (("oracle", cmd_oracle), ("replay", cmd_replay), ("live", cmd_live)):
        s = sub.add_parser(name); s.add_argument("work"); s.add_argument("out"); s.add_argument("--limit", type=int, default=32)
        s.add_argument("--arm", default="baseline"); s.add_argument("--variant", default="A0"); s.add_argument("--ids"); s.set_defaults(f=fn)
    s = sub.add_parser("report"); s.add_argument("dir"); s.set_defaults(f=cmd_report)
    args = ap.parse_args()
    args.f(args)
