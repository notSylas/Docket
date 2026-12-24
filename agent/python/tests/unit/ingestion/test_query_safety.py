"""Safety boundaries using temporary real storage and fake inference only."""
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select

from docket.core.db.models import Chunk, Source, SourceStatus
from docket.knowledge.evidence.structure_store import load_structure
from docket.knowledge.retrieval.authorization import evidence_scope, restrict_versions
from docket.knowledge.retrieval.continuity import bridge_boundaries
from docket.knowledge.retrieval.hybrid import fts_search, vector_search, expand_table_captions, resolve_explicit_tables
from docket.knowledge.retrieval.resolver import ChunkNotFoundError, EvidenceResolver
from docket.knowledge.documents import identity_first
from docket.intelligence.query.scope import QueryScope
from docket.documents.structure.reader import StructureReader
from docket.intelligence.tables.engine import TableEngine
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.plan import parse_plan
from docket.intelligence.tables.entities import bind_entity, check_entity_result
from docket.intelligence.tables.question import check_plan
from test_table_query import fx, plan, f, _write  # noqa: F401


def test_scope_enforced_before_identity_schema_resolver_and_neighbor_reads(fx, monkeypatch):
    _write(fx.env.folder / 'secret.csv', [['Company', 'Secret'], ['Restricted Entity', 'PRIVATE_PAYLOAD']])
    fx.versions = fx.ingest()
    allowed = fx.versions['orders.csv']
    denied = fx.versions['secret.csv']
    engine = fx.env.session_factory.kw['bind']
    resolver = EvidenceResolver(fx.env.session_factory)
    with fx.env.session_factory() as session:
        denied_chunk = session.scalar(select(Chunk.id).where(Chunk.evidence_version_id == denied))
    denied_evidence = resolver.resolve(denied_chunk)
    from docket.intelligence.agent.tools import make_read_evidence_tool
    from docket.knowledge.evidence.workbook_reader import WorkbookReader, WorkbookReadError
    tool = make_read_evidence_tool(resolver=resolver, boundary_provider=lambda: [allowed])
    assert 'PRIVATE_PAYLOAD' not in tool.invoke({'chunk_id': denied_chunk})
    assert 'chunk not found' in tool.invoke({'chunk_id': denied_chunk})
    with pytest.raises(WorkbookReadError, match='not found'):
        WorkbookReader(session_factory=fx.env.session_factory, store=fx.store, boundary_provider=lambda: [allowed])._pin(denied_chunk)
    with evidence_scope([allowed]):
        openings = identity_first._openings(engine, [allowed, denied], 8)
        assert set(openings) == {allowed}
        with pytest.raises(ChunkNotFoundError):
            resolver.resolve(denied_chunk)
        assert StructureReader(fx.env.session_factory, fx.store).record(denied, [allowed, denied]) is None
        assert load_structure(fx.store, denied, 1) is None
        assert set(TableEngine(fx.env.session_factory, fx.store).records([allowed, denied])) == {allowed}
        assert bridge_boundaries(engine, [denied_evidence]) == []
        assert not fts_search(engine, 'PRIVATE_PAYLOAD', 12)
        assert not fts_search(engine, 'PRIVATE_PAYLOAD', 12, [denied])
        ids = vector_search(fx.env.vector.table, engine, fx.gw, 'PRIVATE_PAYLOAD', 12, scope_version_ids=[allowed, denied])
        assert all(e.evidence_version_id == allowed for e in resolver.resolve_many(ids))
        from docket.knowledge.retrieval.hybrid import RankedChunk
        ranked = [RankedChunk(denied_chunk, 1)]
        assert expand_table_captions(engine, ranked, 'Table I-A', 12) == ranked
        trace = {}
        resolve_explicit_tables(engine, ranked, 'Table I-A', 12, trace=trace)
        assert trace['Table I-A']['status'] == 'unresolved'


def test_outer_scope_covers_fast_routing_and_all_model_inputs(fx, monkeypatch):
    (fx.env.folder / 'secret.txt').write_text('PRIVATE_PAYLOAD Restricted Entity')
    versions = fx.ingest()
    allowed = versions['orders.csv']
    observed = []
    original = identity_first._openings
    def openings(engine, ids, count):
        result = original(engine, ids, count)
        observed.extend(result)
        return result
    monkeypatch.setattr(identity_first, '_openings', openings)
    # Scope by evidence version through the public source document identity.
    from docket.knowledge.sources.documents import document_id_for
    from docket.core.db.models import EvidenceVersion
    with fx.env.session_factory() as session:
        version = session.get(EvidenceVersion, allowed)
        scope = QueryScope.for_documents([document_id_for(version.source_id, version.file_path)])
    result = fx.service(unified_engine_enabled=True, adaptive_thinking_enabled=True,
                        structured_evidence=True).ask('What does the selected document describe?', scope=scope)
    assert set(observed) <= {allowed}
    assert 'PRIVATE_PAYLOAD' not in json.dumps(fx.gw.generate_calls)
    assert 'Restricted Entity' not in json.dumps(fx.gw.generate_calls)
    assert 'PRIVATE_PAYLOAD' not in result.answer


def test_empty_nested_and_concurrent_capabilities_do_not_widen():
    with evidence_scope(['a']):
        with evidence_scope(['b']):
            assert restrict_versions(None) == []
        assert restrict_versions(None) == ['a']
    def read(version):
        with evidence_scope([version]):
            return restrict_versions(['a', 'b'])
    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(read, ['a', 'b'])) == [['a'], ['b']]
    assert restrict_versions(None) is None


def test_cached_table_cannot_execute_after_source_revocation(fx):
    engine = TableEngine(fx.env.session_factory, fx.store)
    records = engine.records(fx.versions.values())
    table = fx.record['tables'][0]
    with fx.env.session_factory() as session:
        session.get(Source, fx.env.source.id).status = SourceStatus.REVOKED
        session.commit()
    with pytest.raises(Refusal, match='no longer available'):
        engine.execute({'operation': 'sum', 'table': table['id'], 'column': 'Units'},
                       fx.versions.values(), records=records)


def test_explicit_entity_cannot_be_replaced_by_another_existing_row(fx):
    table = fx.record['tables'][0]
    p = parse_plan(plan('lookup', table=table['id'], columns=['Region'], filters=[f('Order', 'O-1002')]))
    with pytest.raises(Refusal) as caught:
        check_plan(p, 'What is the Region of order O-1001?', fx.record, table)
    assert caught.value.code == 'entity_mismatch'
    wrong = next(row['id'] for row in table['rows'] if row['cells'][0]['value'] == 'O-1002')
    with pytest.raises(Refusal) as caught:
        check_entity_result('What is the Region of order O-1001?', table, [wrong])
    assert caught.value.code == 'entity_mismatch'


def test_exact_normalized_entity_succeeds_but_unverified_alias_does_not(fx):
    table = fx.record['tables'][0]
    expected = bind_entity('What is the Region of order o-1001?', table)
    assert expected
    check_entity_result('What is the Region of order O-1001?', table, [expected])
    with pytest.raises(Refusal) as caught:
        bind_entity('What is the Region of order first order?', table)
    assert caught.value.code == 'entity_unresolved'


def test_absent_and_ambiguous_entities_never_substitute_or_claim_absence(fx):
    table = json.loads(json.dumps(fx.record['tables'][0]))
    with pytest.raises(Refusal) as caught:
        bind_entity('What is the Region of order O-9999?', table)
    assert caught.value.code == 'entity_unresolved'
    assert 'does not establish' in caught.value.message
    duplicate = json.loads(json.dumps(table['rows'][0]))
    duplicate['id'] = 'duplicate'
    table['rows'].append(duplicate)
    with pytest.raises(Refusal) as caught:
        bind_entity('What is the Region of order O-1001?', table)
    assert caught.value.code == 'ambiguous_entity'


def test_large_scopes_are_filtered_before_index_materialization(fx, monkeypatch):
    import docket.knowledge.retrieval.hybrid as hybrid
    from sqlalchemy import event
    _write(fx.env.folder / 'secret.csv', [['Company', 'Secret'], ['Restricted Entity', 'PRIVATE_PAYLOAD']])
    versions = fx.ingest()
    allowed = versions['orders.csv']
    engine = fx.env.session_factory.kw['bind']
    monkeypatch.setattr(hybrid, '_FTS_SCOPE_IN_MAX', 0)
    sql_calls = []
    @event.listens_for(engine, 'before_cursor_execute')
    def observed(conn, cursor, statement, params, context, many):
        if 'fts_chunks MATCH' in statement:
            sql_calls.append(statement)
            assert 'json_each' in statement
    with evidence_scope([allowed]):
        assert fts_search(engine, 'PRIVATE_PAYLOAD', 12) == []
    assert sql_calls

    # Exercise scalable retrieval directly, including its projection. The real
    # index query must carry scope and exclude text before to_list is called.
    real = fx.env.vector.table
    projected = []
    class Query:
        def __init__(self, inner):
            self.inner = inner
            self.predicate = ''
            self.fields = None
        def where(self, predicate, **kwargs):
            self.predicate = predicate
            self.inner = self.inner.where(predicate, **kwargs)
            return self
        def select(self, fields):
            self.fields = fields
            self.inner = self.inner.select(fields)
            return self
        def to_list(self):
            assert allowed in self.predicate
            assert self.fields and 'text' not in self.fields and 'vector' not in self.fields
            projected.append(self.fields)
            return self.inner.to_list()
        def __getattr__(self, name):
            def chain(*args, **kwargs):
                self.inner = getattr(self.inner, name)(*args, **kwargs)
                return self
            return chain
    class Table:
        schema = real.schema
        def search(self, vector):
            return Query(real.search(vector))
    rows = hybrid._search_eligible_scalable(Table(), engine, fx.gw.embed('PRIVATE_PAYLOAD'), 12, [allowed])
    assert projected
    assert all(r['evidence_version_id'] == allowed for r in rows)


@pytest.mark.parametrize("name", ["The Example Group", "Bread and Butter"])
def test_exact_source_names_are_not_reinterpreted_as_grammar(fx, name):
    table = json.loads(json.dumps(fx.record["tables"][0]))
    table["columns"][0]["name"] = "Company"
    table["rows"][0]["cells"][0]["value"] = name
    assert bind_entity(f"What is the Region of {name}?", table) == table["rows"][0]["id"]


@pytest.mark.parametrize("proposal", [{"operation": "none"}, RuntimeError("planner unavailable")])
def test_recognized_entity_never_escapes_to_prose_after_failed_planning(fx, proposal):
    fx.gw.plan = proposal
    answer = fx.service().ask("What is the Region of order O-1001?")
    assert answer.abstained and not answer.citations
    assert answer.table_query["refusal"]["code"] == "entity_unresolved"
    assert len(fx.gw.generate_calls) == 1  # Scripted planner only; no prose fallback.
