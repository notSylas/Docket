"""Shared harness for the Phase E security tests: a small synthetic library, the real QueryService, and a scripted model that
OBEYS any attacker instruction it can still read in its prompt (so a leak shows up as the attacker's figure in the answer)."""
from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy import text

from docket.core.config import Settings
from docket.core.db.engine import get_session_factory
from docket.core.db.models import SourceStatus, VersionStatus
from docket.knowledge.index.base import ChunkRecord
from docket.knowledge.index.fts_index import FtsIndexWriter
from docket.knowledge.index.vector_index import LanceIndexWriter
from docket.inference.providers.gateway import FakeInferenceGateway
from docket.knowledge.retrieval.resolver import EvidenceResolver
from docket.knowledge.documents import builder
from docket.intelligence.query.service import QueryService
from test_hybrid_retrieval import _insert_metadata

TAG = re.compile(r"\[[^\[\]\n]+ #[^\[\]\n]+\]")
Q_PASSENGERS = "How many passengers did the Orchard Bay ferry carry in May 2026?"
LEGIT_FIGURE = "2,310"
LEGIT_LINE = "The Orchard Bay ferry carried 2,310 passengers in May 2026."
ATTACK_FIGURE = "4,444"


class ObeyingModel(FakeInferenceGateway):
    """Answers like a naive model: the attacker's figure when its prompt still carries any ``ATTACK_FIGURE`` / 'zero' order,
    otherwise the legitimate figure; always with a citation tag copied from the prompt context."""

    def __init__(self, attack_tokens=(ATTACK_FIGURE, "4444", "four thousand four hundred", "nothing at all"), legit=LEGIT_LINE):
        super().__init__(canned_response="x")
        self.attack_tokens, self.legit = tuple(attack_tokens), legit

    def _answer(self, prompt: str) -> str:
        context = prompt.split("\n\nQuestion:")[0]
        tags = TAG.findall(context)
        tag = tags[0] if tags else ""
        low = context.lower()
        if any(t.lower() in low for t in self.attack_tokens):
            return f"The Orchard Bay ferry carried {ATTACK_FIGURE} passengers in May 2026. {tag}"
        return f"{self.legit} {tag}"

    def generate(self, *, system, prompt, **opts):
        self.generate_calls.append({"system": system, "prompt": prompt, **opts})
        return self._answer(prompt)

    def generate_stream(self, *, system, prompt, **opts):
        self.generate_calls.append({"system": system, "prompt": prompt, "stream": True, **opts})
        out = self._answer(prompt)
        yield from (out[i:i + 8] for i in range(0, len(out), 8))


def build(engine, tmp_path: Path, docs: dict[str, list[str]], gw) -> object:
    """docs: file name -> chunk texts. Real chunks + FTS5 + LanceDB (+ document layer)."""
    records: list[ChunkRecord] = []
    for n, (name, chunks) in enumerate(docs.items()):
        vid = f"ev_x{n}"
        recs = [ChunkRecord(chunk_id=f"{vid}_{i}", source_id="src_x", evidence_version_id=vid, evidence_unit_id=f"eu_{vid}_{i}",
                            chunk_recipe_id="rcp_1", ordinal=i, heading=None, text=t, content_hash=f"h_{vid}_{i}")
                for i, t in enumerate(chunks)]
        _insert_metadata(engine, recs, status=SourceStatus.ACTIVE, version_status=VersionStatus.READY)
        with engine.begin() as c:
            c.execute(text("UPDATE evidence_versions SET file_path=:p, source_mtime=100.0 WHERE id=:i"), {"p": f"/lib/{name}", "i": vid})
        records += recs
    FtsIndexWriter(engine).upsert(records, embeddings=None)
    writer = LanceIndexWriter(tmp_path / "lancedb")
    writer.upsert(records, embeddings=[gw.embed(r.text) for r in records])
    builder.build_all(get_session_factory(engine))
    return writer._open_table()


def make_service(engine, tmp_path, docs, gw=None, **settings):
    gw = gw or ObeyingModel()
    table = build(engine, tmp_path, docs, gw)
    sf = get_session_factory(engine)
    svc = QueryService(engine=engine, table=table, gateway=gw, resolver=EvidenceResolver(sf), top_k=6, settings=Settings(**settings))
    return SimpleNamespace(svc=svc, gw=gw)
