"""Phase 1 -- deterministic evidence acquisition, measured against the verified oracle requirements. NO generative call.

  PY -I acquire.py LIB OUT.json [--ids a,b] [--scoped]

The production path runs unchanged (`QueryService.ask`: route, scope, retrieval, document selection, table discovery, candidate
offering, prompt/context assembly). The only difference: the service's gateway is a recording proxy whose generation calls
never reach a model -- the table planner call gets the refusal plan `{"operation":"none"}`, any other generation call records
its prompt and stops the question. Embedding calls (retrieval) go to the real embedder.

For each question the evidence actually offered is compared with the oracle requirements (documents, tables, operand cells,
verified passages) and every miss is classified: absent from storage / stored but not retrieved / retrieved but not offered /
offered but not visible in the assembled context. Authorization: every content read of a run is checked against the run's
resolved scope, with an extra scoped run per question (only its required documents) and a denied run (everything else).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO / "evals" / "dqc1"))

import devsetup  # noqa: E402
import oracle_spec as S  # noqa: E402
from oracle_replay import materialize, _row_of, _num  # noqa: E402

PLAN_MARK = "table"  # the planner's system prompt is recognised by its own constant, not by a question id


class Stop(Exception):
    pass


def alnum(text: str) -> str:
    return re.sub(r"[^0-9a-z]+", "", str(text).lower())


class RecordingGateway:
    """Delegates everything except generation to the real gateway; generation is recorded and never sent."""

    def __init__(self, real, planner_prompt_marker: str):
        self._real = real
        self._marker = planner_prompt_marker
        self.calls: list[dict] = []
        self.t0 = time.perf_counter()

    def __getattr__(self, name):
        return getattr(self._real, name)

    def generate(self, *, system, prompt, **opts):
        planner = system.startswith(self._marker)
        self.calls.append({"kind": "planner" if planner else "text", "system": system, "prompt": prompt,
                           "t": round(time.perf_counter() - self.t0, 3)})
        if planner:
            return '{"operation":"none"}'
        raise Stop()

    def generate_stream(self, *, system, prompt, **opts):
        self.calls.append({"kind": "text", "system": system, "prompt": prompt, "t": round(time.perf_counter() - self.t0, 3)})
        raise Stop()
        yield  # pragma: no cover


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("lib")
    ap.add_argument("out")
    ap.add_argument("--ids", default="")
    ap.add_argument("--no-scoped", action="store_true")
    a = ap.parse_args()
    harness = devsetup.setup(a.lib)
    spec = {q["id"]: q for q in json.loads((REPO / "evals/dqc1/spec.json").read_text())["questions"]}
    executed = [json.loads(line)["id"] for line in (HERE / "diag_results.jsonl").read_text().splitlines()]
    executed = [i for i in executed if spec[i]["category"] != "followup"]
    ids = [i for i in a.ids.split(",") if i] or executed

    ctx, counter = harness.make_context()
    svc = harness.build_services(ctx, ["dqc1"])["dqc1"]
    from docket.prompts.query import TABLE_PLAN_SYSTEM_PROMPT
    from docket.intelligence.query.scope import QueryScope, resolve as resolve_scope
    from docket.knowledge.sources.documents import document_id_for
    from docket.intelligence.query.signals import load_eligible_versions
    from docket.documents.structure.passages import load_chunks
    from docket.intelligence.tables.engine import TableEngine
    from docket.intelligence.tables.units import cell_text
    from oracle_replay import build_table_query, ScriptedGateway, StageRecorder
    from docket.intelligence.tables import query as tq_module

    eligible = load_eligible_versions(svc._engine)
    by_name = {}
    for v in eligible:
        by_name.setdefault(Path(getattr(v, "path", "") or "").name, []).append(v)
    allowed_all = [v.version_id for v in eligible]
    real_gateway = svc._gateway

    # ---- reads: every content read is recorded with the versions it touched ------------------------------------------
    reads: list[dict] = []
    orig_records = TableEngine.records

    def records_spy(self, allowed_version_ids):
        allowed = set(allowed_version_ids)
        out = orig_records(self, allowed)
        reads.append({"via": "table_records", "requested": sorted(allowed), "returned": sorted(out)})
        return out
    TableEngine.records = records_spy
    orig_resolve_many, orig_resolve = ctx.resolver.resolve_many, ctx.resolver.resolve

    def versions_of(items):
        return sorted({getattr(e, "evidence_version_id", None) for e in items if getattr(e, "evidence_version_id", None)})

    def resolve_many_spy(ids):
        out = orig_resolve_many(ids)
        reads.append({"via": "resolver", "versions": versions_of(out)})
        return out

    def resolve_spy(chunk_id):
        out = orig_resolve(chunk_id)
        reads.append({"via": "resolver", "versions": versions_of([out]) if out is not None else []})
        return out
    ctx.resolver.resolve_many, ctx.resolver.resolve = resolve_many_spy, resolve_spy

    captured_candidates: list = []
    orig_candidates = tq_module.TableQuery.candidates

    def candidates_spy(self, *args, **kwargs):
        out = orig_candidates(self, *args, **kwargs)
        captured_candidates.append(out)
        return out
    tq_module.TableQuery.candidates = candidates_spy

    # ---- oracle requirements -----------------------------------------------------------------------------------------
    g, rec = ScriptedGateway(), StageRecorder()
    tq, eng = build_table_query(svc, g, rec, tq_module)
    all_records = eng.records(set(allowed_all))
    name_of = {vid: r["identity"]["file_name"] for vid, r in all_records.items()}

    def required_tables(qid):
        entry = S.SPEC.get(qid)
        found, bad = set(), []
        for run in (entry or {}).get("runs", []):
            if (S.STRICT.get(qid, {}).get("roles", {}).get(run["label"]) == "probe"):
                continue
            order: list = []
            try:
                materialize(run["plan"], all_records, order)
            except Exception as exc:  # noqa: BLE001
                bad.append(str(exc)[:120])
                continue
            found |= {t["id"] for _v, _r, t in order}
        return found, bad

    def chunk_texts(version_ids):
        out = {}
        with eng._session_factory() as session:
            for vid in version_ids:
                for ch in load_chunks(session, vid):
                    out[ch.chunk_id] = (vid, ch.text)
        return out

    stored_cache: dict[str, dict] = {}

    def stored(vid):
        if vid not in stored_cache:
            stored_cache[vid] = chunk_texts([vid])
        return stored_cache[vid]

    def doc_versions(doc):
        return [v.version_id for v in eligible if Path(v.path).name == doc]

    def coverage(key, texts):
        """Fraction of the passage (alphanumerics only, sliding 32-char windows) found in the given texts."""
        if not key:
            return 0.0
        if len(key) <= 32:
            return 1.0 if any(key in t for t in texts) else 0.0
        windows = [key[i:i + 32] for i in range(0, len(key) - 31, 16)]
        return sum(any(w in t for t in texts) for w in windows) / len(windows)

    results = []
    for qid in ids:
        item = spec[qid]
        entry = S.STRICT.get(qid, {})
        docs = list(item["docs"])
        row: dict = {"id": qid, "category": item["category"], "docs": docs}
        req_tables, bad = required_tables(qid)
        row["required"] = {"documents": docs, "tables": sorted(req_tables), "table_selectors_unlocated": bad,
                           "operands": len(entry.get("expect", [])), "passages": len([p for p in item.get("passages") or [] if p.get("kind") not in ("xlsx", "csv")])}

        def run_once(scope):
            reads.clear()
            captured_candidates.clear()
            gateway = RecordingGateway(real_gateway, TABLE_PLAN_SYSTEM_PROMPT[:40])
            svc._gateway = gateway
            before = counter.snapshot().get("gen_calls", 0)
            t = time.perf_counter()
            route = {}
            try:
                res = svc.ask(item["question"], scope=scope)
                route = {"returned": True, "abstained": res.abstained, "answer_head": res.answer[:160]}
            except Stop:
                route = {"returned": False}
            finally:
                svc._gateway = real_gateway
            total = round(time.perf_counter() - t, 3)
            gen = counter.snapshot().get("gen_calls", 0) - before
            return gateway, total, gen, route

        # retrieval alone (what the text path and the table candidates start from)
        t = time.perf_counter()
        ranked = svc._hybrid(item["question"], None, None)
        row["latency_retrieval_s"] = round(time.perf_counter() - t, 3)
        ranked_ids = [r.chunk_id for r in ranked]
        evid = {e.chunk_id: e for e in orig_resolve_many(ranked_ids)}
        ranked_docs = sorted({Path(e.source_display_name).name for e in evid.values()})
        ranked_text = {cid: e.text for cid, e in evid.items()}
        row["retrieved"] = {"chunks": len(ranked_ids), "documents": ranked_docs}

        # the full production route, generation stubbed
        gateway, total, gen, route = run_once(None)
        row["generative_calls"] = gen
        row["latency_route_s"] = total
        planner = next((c for c in gateway.calls if c["kind"] == "planner"), None)
        text = next((c for c in gateway.calls if c["kind"] == "text"), None)
        row["route"] = {**route, "planner_called": planner is not None, "text_prompt": text is not None,
                        "t_planner_prompt_s": planner["t"] if planner else None, "t_text_prompt_s": text["t"] if text else None}
        offered: list[tuple[str, str, dict, dict]] = []  # (alias, version_id, record, table)
        if planner:
            for m in re.finditer(r'^T(\d+): file "([^"]+)"(?:, sheet "([^"]*)")?, (\d+) rows', planner["prompt"], re.M):
                offered.append((f"T{m.group(1)}", m.group(2), m.group(3), int(m.group(4))))
        row["offered_tables"] = [{"alias": a_, "file": f, "sheet": s_, "rows": n} for a_, f, s_, n in offered]
        # the exact tables production offered: the return value of the production candidates() step for this question
        offered_full = list(captured_candidates[-1]) if captured_candidates and planner else []
        offered_ids = [t["id"] for _v, _r, t in offered_full]
        row["offered_table_ids"] = offered_ids
        if planner:
            row["offered_matches_planner_prompt"] = [(r["identity"]["file_name"], t.get("sheet")) for _v, r, t in offered_full] == [(f, s_ or None) for _a, f, s_, _n in offered]
        planner_prompt = planner["prompt"] if planner else ""
        text_prompt = text["prompt"] if text else ""

        # ---- requirement check -------------------------------------------------------------------------------------
        have_docs = set(ranked_docs) | {name_of[v] for v, _r, _t in offered_full} if planner else set(ranked_docs)
        row["document_recall"] = {"required": docs, "found": [d for d in docs if d in have_docs], "missing": [d for d in docs if d not in have_docs]}
        row["table_recall"] = {"required": sorted(req_tables), "offered": sorted(set(offered_ids) & req_tables) if planner else [],
                               "missing": sorted(req_tables - set(offered_ids)) if planner else sorted(req_tables)}
        operands = []
        offered_by_id = {t["id"]: (v, r, t) for v, r, t in offered_full} if planner else {}
        all_tables = {t["id"]: (v, r, t) for v, r in all_records.items() for t in r["tables"]}
        for e in entry.get("expect", []):
            where = None
            stored_at = None
            for tid, (v, r, t) in all_tables.items():
                if r["identity"]["file_name"] != e["doc"]:
                    continue
                for rw in t["rows"]:
                    if _row_of(rw.get("locator")) != e["row"]:
                        continue
                    if any(_num(cell_text(c)) == _num(e["cell"]) for c in rw["cells"]):
                        stored_at = tid
                        if tid in offered_by_id and where is None:
                            where = (tid, rw)
            visible = False
            if where is not None:
                tid, rw = where
                label = next((cell_text(c) for c in rw["cells"] if c.get("value_type", "text") == "text" and cell_text(c).strip()), "")
                col_tail = alnum(e["col"].split(" / ")[-1])[:24]
                visible = bool(alnum(label)) and alnum(label) in alnum(planner_prompt) and col_tail in alnum(planner_prompt)
            operands.append({"doc": e["doc"], "row": e["row"], "col": e["col"], "cell": e["cell"],
                             "in_storage": stored_at is not None, "in_offered_table": where is not None, "visible_in_planner_context": visible})
        row["operands"] = operands
        # ---- verified passages --------------------------------------------------------------------------------------
        offered_chunks = {}
        for _v, _r, t in (offered_full if planner else []):
            ids_ = {p for rw in t["rows"] for p in rw["passages"]}
            for c_, e_ in ((e.chunk_id, e) for e in orig_resolve_many(sorted(ids_))):
                offered_chunks[c_] = e_.text
        passages = []
        for p in item.get("passages") or []:
            if p.get("kind") in ("xlsx", "csv"):
                continue  # a spreadsheet row is checked as an operand (source identity), not as printed text
            key = alnum(p["text"])
            stored_texts = [alnum(tx) for vid in doc_versions(p["doc"]) for _c, (_v, tx) in stored(vid).items()]
            ranked_norm = [alnum(tx) for tx in ranked_text.values()]
            offered_norm = [alnum(tx) for tx in offered_chunks.values()]
            passages.append({
                "doc": p["doc"], "kind": p.get("kind"), "chars": len(p["text"]),
                "in_storage": coverage(key, stored_texts) >= 0.9,
                "retrieved": coverage(key, ranked_norm) >= 0.9,
                "in_offered_tables": coverage(key, offered_norm) >= 0.9,
                "in_text_prompt": bool(text_prompt) and coverage(key, [alnum(text_prompt)]) >= 0.9,
            })
        row["passages"] = passages
        row["context_bytes"] = {"planner_prompt": len(planner_prompt), "text_prompt": len(text_prompt)}
        # ---- classification -----------------------------------------------------------------------------------------
        def passage_ok(p):
            return p["in_offered_tables"] or p["in_text_prompt"] or (p["retrieved"] and not (planner and not text))
        missing = []
        if row["document_recall"]["missing"]:
            missing.append("document")
        if req_tables and row["table_recall"]["missing"]:
            missing.append("table")
        for o in operands:
            if not o["in_storage"]:
                missing.append("operand_absent_from_storage")
            elif not o["in_offered_table"]:
                missing.append("operand_table_not_offered")
            elif not o["visible_in_planner_context"]:
                missing.append("operand_not_visible_in_context")
        for p in passages:
            if not p["in_storage"]:
                missing.append("passage_absent_from_storage")
            elif not (p["in_offered_tables"] or p["in_text_prompt"]):
                missing.append("passage_retrieved_not_in_context" if p["retrieved"] else "passage_stored_not_retrieved")
        row["losses"] = sorted(set(missing))
        row["complete_evidence"] = not missing
        results.append(row)
        print(qid, "gen", gen, "route", "planner" if planner else "-", "text" if text else "-", "tables", len(offered_ids), "complete", row["complete_evidence"], row["losses"], flush=True)

        # ---- authorization --------------------------------------------------------------------------------------
        if not a.no_scoped:
            req_versions = sorted({v for d in docs for v in doc_versions(d)})
            ranked_other = [v for v in dict.fromkeys(e.evidence_version_id for e in evid.values()) if v not in req_versions]
            other = (ranked_other + [v for v in allowed_all if v not in req_versions and v not in ranked_other])[:3]  # a scope that excludes the required documents
            auth = {}
            if not req_versions:
                row["authorization"] = {"skipped": "required document has no eligible version"}
            for label, vids in (() if not req_versions else (("scoped_to_required", req_versions), ("denied_required", other))):
                docs_ids = [document_id_for(v.source_id, v.path) for v in eligible if v.version_id in set(vids)]
                scope = QueryScope.for_documents([d for d in docs_ids if d], label=label)
                boundary = resolve_scope(svc._engine, scope)
                gw, total_s, gen_s, route_s = run_once(scope)
                touched = set()
                for rd in reads:
                    touched |= set(rd.get("versions") or []) | set(rd.get("returned") or [])
                allowed_set = set(boundary.version_ids or [])
                outside = sorted(touched - allowed_set)
                auth[label] = {"scope_versions": len(allowed_set), "versions_read": len(touched), "reads_outside_scope": outside,
                               "generative_calls": gen_s, "route": route_s, "t_s": total_s}
            row["authorization"] = auth or row.get("authorization")
            results[-1] = row

    summary = summarize(results)
    Path(a.out).write_text(json.dumps({"harness": "acquire.py", "model_calls": sum(r["generative_calls"] for r in results),
                                       "summary": summary, "questions": results}, indent=1, default=str))
    print(json.dumps(summary, indent=1))
    TableEngine.records = orig_records
    tq_module.TableQuery.candidates = orig_candidates


def summarize(rows):
    n = len(rows)
    table_rows = [r for r in rows if r["required"]["tables"]]
    ops = [o for r in rows for o in r["operands"]]
    pas = [p for r in rows for p in r["passages"]]
    lat = sorted(r["latency_route_s"] for r in rows)
    viol = sum(len(v["reads_outside_scope"]) for r in rows for v in [x for x in (r.get("authorization") or {}).values() if isinstance(x, dict) and "reads_outside_scope" in x])
    return {
        "questions": n,
        "generative_calls": sum(r["generative_calls"] for r in rows),
        "required_document_recall": f'{sum(len(r["document_recall"]["found"]) for r in rows)}/{sum(len(r["required"]["documents"]) for r in rows)}',
        "required_table_recall": f'{sum(len(r["table_recall"]["offered"]) for r in table_rows)}/{sum(len(r["table_recall"]["required"]) for r in table_rows)}',
        "operand_in_offered_table": f'{sum(o["in_offered_table"] for o in ops)}/{len(ops)}',
        "operand_visible_in_planner_context": f'{sum(o["visible_in_planner_context"] for o in ops)}/{len(ops)}',
        "passages_in_storage": f'{sum(p["in_storage"] for p in pas)}/{len(pas)}',
        "passages_retrieved": f'{sum(p["retrieved"] for p in pas)}/{len(pas)}',
        "passages_in_assembled_context": f'{sum(p["in_offered_tables"] or p["in_text_prompt"] for p in pas)}/{len(pas)}',
        "complete_evidence_questions": f'{sum(r["complete_evidence"] for r in rows)}/{n}',
        "loss_counts": {k: sum(k in r["losses"] for r in rows) for k in sorted({x for r in rows for x in r["losses"]})},
        "authorization_reads_outside_scope": viol,
        "latency_route_s": {"median": lat[len(lat) // 2], "max": lat[-1]} if lat else None,
        "latency_retrieval_s_median": sorted(r["latency_retrieval_s"] for r in rows)[len(rows) // 2] if rows else None,
    }


if __name__ == "__main__":
    main()
