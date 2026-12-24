"""One bounded paired pilot. No retries, warm-up generations or question tuning.

Run with backend/.venv/bin/python -I. Child processes choose baseline/current
source roots before importing Docket. Only selection.json contains questions.
"""
import hashlib
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).parent
WORK = ROOT / "local-archive/query-simplification-pilot"
BASE = Path("/tmp/docket-query-baseline")
SELECTION = json.loads((HERE / "selection.json").read_text())


def one(arm, case_id):
    config_file = ROOT / "evals/qual100/candidate.json"
    config = json.loads(config_file.read_text())["settings"]
    for key, value in config.items():
        if value is not None:
            os.environ["DOCKET_" + key.upper()] = json.dumps(value) if not isinstance(value, str) else value
    data = WORK / arm / "lib"
    os.environ["DOCKET_DATA_DIR"] = str(data)
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    sys.path.insert(0, str((BASE if arm == "baseline" else ROOT) / "backend/src"))
    from docket.interfaces.cli.context import AppContext
    from docket.intelligence.query.service import QueryService
    from docket.intelligence.query.scope import QueryScope
    from docket.knowledge.sources.documents import document_id_for
    from docket.core.db.models import EvidenceVersion
    from docket.core.config import Settings
    from docket.documents.parsing.tokens import get_token_counter
    from docket.knowledge.retrieval.resolver import EvidenceResolver
    from sqlalchemy import select, event
    import docket.knowledge.documents.identity_first as identity
    import docket.documents.structure.reader as sr
    import docket.intelligence.tables.engine as te

    item = next(q for q in SELECTION["items"] if q["id"] == case_id)
    ctx = AppContext()
    get_token_counter()  # tokenizer initialization is common setup, no model generation
    with ctx.session_factory() as session:
        versions = {Path(v.file_path).name: v for v in session.execute(select(EvidenceVersion)).scalars()}
    scope = None
    if item["scope"]:
        v = versions[item["scope"]]
        scope = QueryScope.for_documents([document_id_for(v.source_id, v.file_path)])
    allowed = {v.id for v in versions.values()} if scope is None else {versions[item["scope"]].id}
    audit = {"reads": [], "structured_reads": [], "model_calls": [], "sql_reads": [], "violations": []}
    def observed(kind, version, chunks=()):
        audit["reads"].append({"kind": kind, "version": version, "chunks": list(chunks)})
        if version not in allowed:
            audit["violations"].append({"kind": kind, "version": version})
    original_resolve = EvidenceResolver.resolve_many
    def resolve(self, ids):
        result = original_resolve(self, ids)
        for e in result:
            observed("resolved", e.evidence_version_id, [e.chunk_id])
        return result
    EvidenceResolver.resolve_many = resolve
    original_openings = identity._openings
    def openings(engine, ids, count):
        result = original_openings(engine, ids, count)
        for v, rows in result.items():
            observed("identity_opening", v, [r[0] for r in rows])
        return result
    identity._openings = openings
    for module in (sr, te):
        original = module.load_chunks
        def chunks(session, version, _original=original):
            result = _original(session, version)
            observed("stored_chunks", version, [c.chunk_id for c in result])
            return result
        module.load_chunks = chunks
    original_record = sr.StructureReader.record
    def record(self, version, ids):
        result = original_record(self, version, ids)
        if result:
            observed("structured_record", version)
            audit["structured_reads"].append({"version": version, "tables": [t["id"] for t in result["tables"]]})
        return result
    sr.StructureReader.record = record
    @event.listens_for(ctx.engine, "before_cursor_execute")
    def sql_read(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            audit["sql_reads"].append({"sql": statement, "parameters": parameters})
    class BudgetExceeded(BaseException):
        pass
    # Charge actual Ollama generation requests, including any gateway-level
    # compatibility retry, rather than just counting QueryService calls.
    import ollama
    server_generate = ollama.generate
    server_calls = []
    def charged_generate(*args, **kwargs):
        ledger = WORK / "budget.json"
        state = json.loads(ledger.read_text())
        if state["generations"] >= 36:
            raise BudgetExceeded("36-call budget exhausted before sending a request")
        state["generations"] += 1
        ledger.write_text(json.dumps(state))
        server_calls.append({"ordinal": state["generations"], **kwargs})
        return server_generate(*args, **kwargs)
    ollama.generate = charged_generate
    class Gateway:
        def __init__(self, inner):
            self.inner = inner
        def generate(self, **kwargs):
            entry = dict(kwargs)
            audit["model_calls"].append(entry)
            t = time.perf_counter()
            entry["output"] = self.inner.generate(**kwargs)
            entry["seconds"] = time.perf_counter() - t
            return entry["output"]
        def generate_stream(self, **kwargs):
            yield self.generate(**kwargs)
        def __getattr__(self, name):
            return getattr(self.inner, name)
    service = QueryService(engine=ctx.engine, table=ctx.vector_writer.table, gateway=Gateway(ctx.gateway),
                           resolver=ctx.resolver, settings=Settings(**config, data_dir=data),
                           manifest_guard=ctx.index_manifest_guard)
    t = time.perf_counter()
    try:
        result = service.ask(item["question"], scope=scope)
        output = result.model_dump(mode="json")
    except BudgetExceeded as exc:
        output = {"error": str(exc), "abstained": True, "answer": ""}
    output.update(id=case_id, arm=arm, completed_seconds=time.perf_counter()-t,
                  generation_calls=len(server_calls), audit=audit, actual_server_calls=server_calls,
                  allowed_versions=sorted(allowed), settings=config,
                  config_sha256=hashlib.sha256(config_file.read_bytes()).hexdigest())
    # Store the exact cited source text for claim-by-claim grading, separately
    # from generated output. Resolving it is inside the same outer scope.
    output["cited_sources"] = [e.__dict__ for e in ctx.resolver.resolve_many([c["chunk_id"] for c in output.get("citations", [])])]
    (WORK / f"{arm}-{case_id}.json").write_text(json.dumps(output, indent=2, default=str))
    print(arm, case_id, round(output["completed_seconds"], 2), output["generation_calls"], flush=True)


def main():
    if len(sys.argv) == 3:
        return one(*sys.argv[1:])
    assert not (WORK / "budget.json").exists(), "one pilot only: do not repeat or reset its budget"
    assert (BASE / "backend/src/docket/intelligence/query/service.py").exists()
    # One immutable imported snapshot, identical byte copies for both arms.
    for arm in ("baseline", "simplified"):
        shutil.copytree(WORK / "lib", WORK / arm / "lib")
    order = []
    rng = random.Random(SELECTION["seed"])
    for q in SELECTION["items"]:
        arms = ["baseline", "simplified"]
        rng.shuffle(arms)
        order += [(a, q["id"]) for a in arms]
    (WORK / "order.json").write_text(json.dumps(order, indent=2))
    (WORK / "budget.json").write_text(json.dumps({"requests": 0, "generations": 0}))
    for arm, case_id in order:
        state = json.loads((WORK / "budget.json").read_text())
        assert state["requests"] < 24 and state["generations"] < 36
        state["requests"] += 1
        (WORK / "budget.json").write_text(json.dumps(state))
        subprocess.run([sys.executable, "-I", __file__, arm, case_id], check=True)


if __name__ == "__main__":
    main()
