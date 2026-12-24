"""Reader versus lifecycle-writer capabilities, scratch SQLite only."""
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from docket.core.db.engine import get_readonly_engine
from docket.interfaces.cli.context import AppContext
from docket.inference.providers.gateway import FakeInferenceGateway


@pytest.fixture
def roles(tmp_path):
    writer = AppContext.for_testing(data_dir=tmp_path, gateway=FakeInferenceGateway())
    with writer.engine.begin() as db:
        db.execute(text('CREATE TABLE synthetic_reader_role (value TEXT)'))
        db.execute(text("INSERT INTO synthetic_reader_role VALUES ('before')"))
    reader = writer.query_reader
    yield writer, reader
    reader.engine.dispose()
    writer.engine.dispose()


def test_reader_rejects_sql_writes_even_if_query_only_is_disabled(roles):
    writer, reader = roles
    assert reader.engine is not writer.engine and reader.resolver is not writer.resolver
    with reader.engine.connect() as db:
        assert db.execute(text('PRAGMA query_only')).scalar() == 1
        with pytest.raises(OperationalError, match='readonly'):
            db.execute(text("UPDATE synthetic_reader_role SET value='forbidden'"))
        db.rollback()
        db.execute(text('PRAGMA query_only=OFF'))
        with pytest.raises(OperationalError, match='readonly'):
            db.execute(text("UPDATE synthetic_reader_role SET value='still-forbidden'"))


def test_authorized_writer_remains_functional_and_reader_sees_new_commits(roles):
    writer, reader = roles
    with reader.engine.connect() as db:
        assert db.execute(text('SELECT value FROM synthetic_reader_role')).scalar() == 'before'
    with writer.engine.begin() as db:
        db.execute(text("UPDATE synthetic_reader_role SET value='authorized'"))
    with reader.engine.connect() as db:
        assert db.execute(text('SELECT value FROM synthetic_reader_role')).scalar() == 'authorized'


def test_reader_does_not_create_a_missing_library(tmp_path):
    path = tmp_path / 'missing' / 'db.sqlite'
    engine = get_readonly_engine(path)
    try:
        with pytest.raises(OperationalError): engine.connect()
        assert not path.parent.exists()
    finally:
        engine.dispose()


def test_worker_service_receives_reader_and_retains_removal_writer(roles, monkeypatch):
    from docket.interfaces.worker import build_methods
    writer, reader = roles
    # No index/model is used. A scripted table handle lets the request reach the factory.
    writer.__dict__['vector_writer'] = type('Index', (), {'table': object()})()
    seen = []
    def factory(context, table):
        seen.append(context)
        raise RuntimeError('stop before any model')
    monkeypatch.setattr('docket.knowledge.sources.removal.resume_removals', lambda context: seen.append(context))
    methods = build_methods(writer, factory)
    with pytest.raises(RuntimeError, match='stop before any model'):
        methods['query.ask']({'question': 'synthetic question'}, lambda *args: None)
    assert seen == [writer, reader]


def test_a_whole_question_runs_on_the_reader_connection(tmp_path, monkeypatch):
    """The real service path (retrieval stubbed, scripted answer) needs no write: any attempt would raise here."""
    from test_evidence_get import Lib

    from docket.core.config import Settings
    from docket.core.db.engine import get_session_factory
    from docket.knowledge.retrieval.hybrid import RankedChunk
    from docket.knowledge.retrieval.resolver import EvidenceResolver
    from docket.intelligence.query import service as service_module

    lib = Lib(tmp_path)
    sid = lib.source('/a')
    cid = lib.chunk(sid, lib.version(sid, file_path='/a/p.txt'), 0, 'Approval is required.')
    label = EvidenceResolver(lib.factory).resolve_many([cid])[0].citation_label
    engine = get_readonly_engine(Path(lib.engine.url.database))
    monkeypatch.setattr(service_module, 'hybrid_search', lambda **kw: [RankedChunk(chunk_id=cid, score=1.0)])
    service = service_module.QueryService(
        engine=engine, table=None, resolver=EvidenceResolver(get_session_factory(engine)), settings=Settings(),
        gateway=FakeInferenceGateway(canned_response=f'Approval is required. {label}'))
    result = service.ask('What is required?', mode=service_module.QueryMode.FAST)
    engine.dispose()
    assert result.answer == f'Approval is required. {label}' and not result.answer_checks.get('violations')
