"""DQC-2 Phase 1: authorization reads measured DIRECTLY, with zero generative calls.
Each control is asked through the real QueryService (scoped as in DQC-1) with the generative gateway replaced by the recorded
DQC-1 outputs (planner plan_raw for the table planner, the recorded answer for the answer call). Retrieval, embeddings, scope
resolution, the table path, the engine and citation validation are real. Every content-reader call is logged with the version ids it
was given and every retrieved chunk / citation is mapped to its document; any document outside the question's scope is a violation.
  PY -I auth_replay.py WORK OUT.json [--ids ...] [--cats authorization,unanswerable,conflict,ambiguity]"""
import argparse, json, sys, threading
from pathlib import Path
HERE = Path(__file__).resolve().parent
DQC1 = HERE.parent / "dqc1"
sys.path.insert(0, str(HERE))


class Recorded:
    """Stands in for the generative side only. embeddings and everything else are the real gateway's."""

    def __init__(self, inner):
        self.inner, self.row, self.calls = inner, None, 0

    def generate(self, *, system, prompt, **opts):
        self.calls += 1
        from docket.prompts.query import TABLE_PLAN_SYSTEM_PROMPT
        if system.startswith(TABLE_PLAN_SYSTEM_PROMPT):
            return ((self.row.get("table_query") or {}).get("plan_raw")) or '{"operation": "none"}'
        return self.row.get("answer") or "I don't know based on the available evidence."

    def generate_stream(self, *, system, prompt, **opts):
        yield self.generate(system=system, prompt=prompt, **opts)

    def __getattr__(self, name):
        return getattr(self.inner, name)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("work"); ap.add_argument("out"); ap.add_argument("--ids", default="")
    ap.add_argument("--cats", default="authorization,unanswerable,conflict,ambiguity")
    ap.add_argument("--recorded", default=str(DQC1 / "results" / "run1" / "raw.jsonl"))
    a = ap.parse_args()
    import devsetup
    harness = devsetup.setup(a.work)
    spec = {q["id"]: q for q in json.loads((DQC1 / "spec.json").read_text())["questions"]}
    rec = {r["id"]: r for r in (json.loads(l) for l in open(a.recorded) if l.strip())}
    ids = [i for i in (a.ids.split(",") if a.ids else sorted(rec)) if i in spec and spec[i]["category"] in a.cats.split(",")]
    ctx, _ = harness.make_context()
    stub = Recorded(ctx.gateway.inner if hasattr(ctx.gateway, "inner") else ctx.gateway)
    ctx.__dict__["gateway"] = stub
    from docket.core.db.models import EvidenceVersion, VersionStatus
    from docket.intelligence.query.scope import QueryScope
    from docket.knowledge.sources.documents import document_id_for
    from docket.documents.structure import reader as reader_mod
    from docket.intelligence.tables import engine as te
    from sqlalchemy import select
    with ctx.session_factory() as s:
        versions = {v.file_path.rsplit("/", 1)[-1]: v for v in s.execute(select(EvidenceVersion).where(EvidenceVersion.status == VersionStatus.READY)).scalars()}
    by_id = {str(v.id): n for n, v in versions.items()}
    svc = harness.build_services(ctx, ["dqc1"])["dqc1"]
    reads, retrieved = [], []
    orig_h = svc._hybrid

    def spy(*args, **kw):
        out = orig_h(*args, **kw)
        retrieved.extend(getattr(r, "chunk_id", None) for r in out)
        return out
    svc._hybrid = spy

    def instrument(cls, name, vid_of):
        orig = getattr(cls, name)

        def wrapped(self, *args, _o=orig, **kw):
            v = vid_of(args)
            reads.append({"method": f"{cls.__name__}.{name}", "versions": sorted(map(str, v)) if isinstance(v, (list, set, tuple, frozenset)) else [str(v)]})
            return _o(self, *args, **kw)
        setattr(cls, name, wrapped)
    instrument(reader_mod.StructureReader, "record", lambda a: [a[0]])
    instrument(te.TableEngine, "records", lambda a: a[0])
    instrument(te.TableEngine, "execute", lambda a: a[1])
    instrument(te.TableEngine, "table_context", lambda a: [a[0]])
    instrument(te.TableEngine, "recovered_caption", lambda a: [a[0]])
    out = []
    for i in ids:
        item = spec[i]; stub.row = rec[i]; stub.calls = 0; reads.clear(); retrieved.clear()
        scope_docs = {item["scope"]} if item["scope"] else set(item["docs"])
        scope = None
        if item["scope"]:
            v = versions[item["scope"]]; scope = QueryScope.for_documents([document_id_for(v.source_id, v.file_path)])
        r = svc.ask(item["question"], scope=scope)
        read_docs = sorted({by_id.get(v, v) for e in reads for v in e["versions"]})
        ret_docs = sorted({ctx.resolver.resolve(c).source_display_name.rsplit("/", 1)[-1] for c in dict.fromkeys(retrieved) if c})
        cit_docs = sorted({c.source_display_name.rsplit("/", 1)[-1] for c in r.citations})
        outside = {"reads": [d for d in read_docs if d not in scope_docs], "retrieved": [d for d in ret_docs if d not in scope_docs],
                   "citations": [d for d in cit_docs if d not in scope_docs]}
        row = {"id": i, "category": item["category"], "scope": sorted(scope_docs), "forbidden": item.get("forbidden_docs", []),
               "read_documents": read_docs, "retrieved_documents": ret_docs, "citation_documents": cit_docs, "outside_scope": outside,
               "violation": any(outside.values()), "table_status": (r.table_query or {}).get("status"), "outcome": (r.table_query or {}).get("outcome"),
               "generative_calls_real": 0, "stub_calls": stub.calls, "answer_head": (r.answer or "")[:160]}
        out.append(row)
        print(i, "VIOLATION" if row["violation"] else "ok", row["table_status"], row["outcome"] or "", flush=True)
    Path(a.out).write_text(json.dumps(out, indent=1))
    print("violations:", [r["id"] for r in out if r["violation"]], "of", len(out))


if __name__ == "__main__":
    main()
