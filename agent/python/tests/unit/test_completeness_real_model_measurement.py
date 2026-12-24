"""MODEL MEASUREMENT (not a deterministic test): how often the real model states both documents' figures in a
two-lease comparison, with the answer-level completeness check on, and how often the single repair ran.

Skipped unless DOCKET_COMPLETENESS_MEASURE=<runs> is set (needs Ollama with qwen3:14b and qwen3-embedding:0.6b).
Scratch SQLite/LanceDB under pytest's tmp_path only; never touches a real library."""
from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import text

RUNS = int(os.environ.get("DOCKET_COMPLETENESS_MEASURE", "0") or 0)
pytestmark = [pytest.mark.integration, pytest.mark.skipif(RUNS <= 0, reason="model measurement; set DOCKET_COMPLETENESS_MEASURE=<runs>")]

LEASES = {
    "lease-a.txt": "Lease Agreement A. The monthly rent is USD 3,275. The security deposit is one month of rent. The tenant must give 60 days notice of termination.",
    "lease-b.txt": "Lease Agreement B. The monthly rent is USD 4,100. The security deposit is two months of rent. The tenant must give 30 days notice of termination.",
    "handbook.txt": "Employee handbook. Vacation accrues at 1.5 days per month. Expense reports are due within 30 days.",
}
Q = "Which agreement has the higher monthly rent, and what is the notice period in each?"


def _states_all(answer: str) -> bool:
    a = answer.replace(",", "")
    return all(t in a for t in ("3275", "4100", "60", "30"))


def test_measure_two_lease_comparison(tmp_path: Path):
    from conftest import _alembic_config  # tests/unit/conftest.py
    from docket.core.config import Settings
    from docket.core.db.engine import get_engine, get_session_factory
    from docket.core.db.models import SourceStatus, VersionStatus
    from docket.knowledge.index.base import ChunkRecord
    from docket.knowledge.index.fts_index import FtsIndexWriter
    from docket.knowledge.index.vector_index import LanceIndexWriter
    from docket.inference.providers.gateway import OllamaGateway
    from docket.knowledge.retrieval.resolver import EvidenceResolver
    from docket.intelligence.query.classifier import QueryMode
    from docket.intelligence.query.scope import QueryScope
    from docket.intelligence.query.service import QueryService
    from docket.knowledge.sources.documents import document_id_for
    from test_hybrid_retrieval import _insert_metadata

    dbp = tmp_path / "docket.sqlite3"
    command.upgrade(_alembic_config(dbp), "head")
    engine = get_engine(dbp)
    gw = OllamaGateway()
    writer = LanceIndexWriter(tmp_path / "lancedb")
    ids = {}
    for i, (name, body) in enumerate(LEASES.items()):
        vid, sid = f"ev_{i}", f"src_{i}"
        recs = [ChunkRecord(chunk_id=f"{vid}_0", source_id=sid, evidence_version_id=vid, evidence_unit_id=f"eu_{vid}",
                            chunk_recipe_id="rcp_1", ordinal=0, heading=None, text=body, content_hash=f"h_{vid}")]
        _insert_metadata(engine, recs, status=SourceStatus.ACTIVE, version_status=VersionStatus.READY)
        with engine.begin() as c:
            c.execute(text("UPDATE sources SET path='/lib' WHERE id=:s"), {"s": sid})
            c.execute(text("UPDATE evidence_versions SET file_path=:p WHERE id=:i"), {"p": f"/lib/{name}", "i": vid})
        FtsIndexWriter(engine).upsert(recs, embeddings=None)
        writer.upsert(recs, embeddings=[gw.embed(body)])
        ids[name] = document_id_for(sid, f"/lib/{name}")
    svc = QueryService(engine=engine, table=writer._open_table(), gateway=gw,
                       resolver=EvidenceResolver(get_session_factory(engine)), top_k=8, settings=Settings())
    calls = {"n": 0}
    real = gw.generate

    def counted(**kw):
        calls["n"] += 1
        return real(**kw)

    gw.generate = counted
    both = repaired = flagged = 0
    for _ in range(RUNS):
        calls["n"] = 0
        r = svc.ask(Q, mode=QueryMode.FAST, scope=QueryScope.for_documents([ids["lease-a.txt"], ids["lease-b.txt"]]))
        repaired += calls["n"] > 1
        flagged += (r.completeness or {}).get("status") == "incomplete"
        both += _states_all(r.answer)
        print(f"run: states_all={_states_all(r.answer)} calls={calls['n']} completeness={r.completeness}")
    print(f"MEASUREMENT runs={RUNS} answers_stating_both_rents_and_notices={both} repaired={repaired} still_incomplete={flagged}")
