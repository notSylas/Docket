"""E5 integration smoke test: ask the same questions with the default pipeline and with the unified engine.

Usage (DOCKET_DATA_DIR must be WORK/lib, a scratch library; never a real one):
  DOCKET_STRUCTURED_EVIDENCE=true run_smoke.py ingest WORK     # indexes WORK/docs (built by build_corpus.py)
  run_smoke.py ask WORK                                        # appends one row per (question, config) to WORK/raw.jsonl

One run per configuration. Raw answers go under WORK, which must be outside Git (answer logs are not versioned).
"""
import json
import os
import sys
import time
from pathlib import Path

from sqlalchemy import select

from docket.core.config import Settings
from docket.core.db.models import EvidenceVersion, VersionStatus
from docket.interfaces.cli.context import AppContext
from docket.intelligence.query.scope import QueryScope
from docket.intelligence.query.service import QueryService
from docket.knowledge.sources.documents import document_id_for

HERE = Path(__file__).parent


def context(root: Path) -> AppContext:
    assert Path(os.environ["DOCKET_DATA_DIR"]) == root / "lib", "DOCKET_DATA_DIR must be WORK/lib"
    ctx = AppContext()
    assert ctx.settings.data_dir == root / "lib"
    return ctx


def ingest(root: Path) -> None:
    ctx = context(root)
    assert ctx.settings.structured_evidence, "set DOCKET_STRUCTURED_EVIDENCE=true for the ingest"
    manager = ctx.source_manager
    sources = manager.list_sources()
    source = sources[0] if sources else manager.register_source(root / "docs")
    result = ctx.pipeline.run_ingestion_for_source(source.id)
    print("ingest", result.status, result.files_processed, result.files_failed, flush=True)


def ask(root: Path) -> None:
    ctx = context(root)
    spec = json.loads((HERE / "spec.json").read_text())
    with ctx.session_factory() as session:
        versions = {v.file_path.rsplit("/", 1)[-1]: v for v in session.execute(
            select(EvidenceVersion).where(EvidenceVersion.status == VersionStatus.READY)).scalars()}

    def service(unified: bool) -> QueryService:
        return QueryService(engine=ctx.engine, table=ctx.vector_writer.table, gateway=ctx.gateway, resolver=ctx.resolver,
                            settings=Settings(unified_engine_enabled=unified), manifest_guard=ctx.index_manifest_guard)

    services = {"default": service(False), "unified": service(True)}
    services["default"].ask("What is in the staff register?")  # warm the models
    out = root / "raw.jsonl"
    done = {(r["id"], r["config"]) for r in map(json.loads, out.read_text().splitlines())} if out.exists() else set()
    for position, question in enumerate(spec["questions"]):
        scope = None
        if question["scope"]:
            v = versions[question["scope"]]
            scope = QueryScope.for_documents([document_id_for(v.source_id, v.file_path)])
        for config in (["default", "unified"] if position % 2 == 0 else ["unified", "default"]):
            if (question["id"], config) in done:
                continue
            started = time.time()
            try:
                r = services[config].ask(question["question"], scope=scope)
                row = {"answer": r.answer, "abstained": r.abstained, "mode": r.mode, "warnings": r.validation_warnings,
                       "table_query": r.table_query, "unified": r.unified, "doc_layer": r.doc_layer,
                       "claim_verification": r.claim_verification,
                       "citations": [{"label": c.citation_label, "chunk_id": c.chunk_id, "document": c.source_display_name,
                                      "text": ctx.resolver.resolve(c.chunk_id).text} for c in r.citations]}
            except Exception as exc:  # noqa: BLE001
                row = {"error": f"{type(exc).__name__}: {exc}"}
            row.update(id=question["id"], config=config, seconds=round(time.time() - started, 2))
            with out.open("a") as stream:
                stream.write(json.dumps(row, default=str) + "\n")
            print(question["id"], config, row["seconds"], (row.get("unified") or {}).get("route"), "|",
                  (row.get("answer") or row.get("error") or "")[:120].replace("\n", " "), flush=True)
    print("DONE")


if __name__ == "__main__":
    {"ingest": ingest, "ask": ask}[sys.argv[1]](Path(sys.argv[2]))
