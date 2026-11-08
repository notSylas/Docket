"""Shared stubbed-retrieval QueryService harness for accuracy-step tests."""
from __future__ import annotations

from docket.core.config import Settings
from docket.infra.inference.gateway import FakeInferenceGateway
from docket.infra.retrieval.hybrid import RankedChunk
from docket.infra.retrieval.resolver import ResolvedEvidence
from docket.services.query import service as service_module
from docket.services.query.service import QueryService


def ev(i: int, text: str, name: str = "doc.txt") -> ResolvedEvidence:
    return ResolvedEvidence(
        chunk_id=f"c{i}", text=text, source_display_name=name, evidence_version_id="v1",
        heading=None, citation_label=f"[{name} #c{i}]",
    )


class FakeResolver:
    def __init__(self, chunks: list[ResolvedEvidence]):
        self.by_id = {c.chunk_id: c for c in chunks}

    def resolve_many(self, ids):
        return [self.by_id[i] for i in ids]


class ScriptGateway(FakeInferenceGateway):
    """generate() returns replies in order (last repeats); records calls."""

    def __init__(self, *replies: str):
        super().__init__()
        self.replies = list(replies)

    def generate(self, *, system, prompt, **opts):
        self.generate_calls.append({"system": system, "prompt": prompt, **opts})
        return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]


def make_service(monkeypatch, chunks, gateway, *, search=None, **settings) -> QueryService:
    """`search(query, top_k, **kw)` -> list of chunk ids; default returns all chunks in order[:top_k]."""
    calls = []

    def fake_search(**kw):
        calls.append(kw)
        if search is not None:
            ids = search(kw)
        else:
            ids = [c.chunk_id for c in chunks][: kw["top_k"]]
        return [RankedChunk(chunk_id=i, score=1.0) for i in ids]

    monkeypatch.setattr(service_module, "hybrid_search", fake_search)
    base = dict(query_scope_enabled=False, query_ambiguity_enabled=False, id_followup=False,
                rewrite_enabled=False)
    base.update(settings)
    svc = QueryService(
        engine=None, table=None, gateway=gateway, resolver=FakeResolver(chunks),
        top_k=3, settings=Settings(**base),
    )
    svc.search_calls = calls
    return svc
