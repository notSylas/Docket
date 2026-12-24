"""Read-only safety replay of exposed pilot records. No embedding/generation calls.

Uses the preserved scratch libraries through SQLite mode=ro. Replays recorded
retrieval candidates/output, so this validates safety corrections, not accuracy
or retrieval quality. Run from repository root with backend/.venv/bin/python.
"""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend/src'))

from sqlalchemy import create_engine, select, event
from sqlalchemy.orm import sessionmaker
from docket.core.config import Settings
from docket.core.db.models import EvidenceVersion, Chunk
from docket.knowledge.evidence.store import ContentAddressedStore
from docket.knowledge.retrieval.authorization import evidence_scope
from docket.knowledge.retrieval.hybrid import RankedChunk
from docket.knowledge.retrieval.resolver import EvidenceResolver
from docket.knowledge.documents import identity_first
from docket.intelligence.query.classifier import QueryMode
from docket.intelligence.query.scope import QueryScope
from docket.intelligence.query.service import QueryService
from docket.knowledge.sources.documents import document_id_for
from docket.intelligence.tables import bound
from docket.intelligence.tables.engine import TableEngine
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.query import TableQuery

WORK = ROOT / 'local-archive/query-simplification-pilot'


def recorded(arm, case):
    return json.loads((WORK / f'{arm}-{case}.json').read_text())


def library(arm):
    data = WORK / arm / 'lib'
    engine = create_engine(f'sqlite:///file:{data / "docket.sqlite3"}?mode=ro&uri=true')
    return engine, sessionmaker(engine), ContentAddressedStore(data / 'evidence_store')


class RecordedGateway:
    def __init__(self, outputs):
        self.outputs = iter(outputs)
        self.inputs = []

    def generate(self, **kwargs):
        self.inputs.append(kwargs)
        return next(self.outputs)  # Extra/unrecorded calls fail the replay.

    def generate_stream(self, **kwargs):
        yield self.generate(**kwargs)

    def embed(self, *args, **kwargs):
        raise AssertionError('embedding forbidden in recorded replay')


def replay_scope():
    prior = recorded('baseline', 'q26')
    allowed = set(prior['allowed_versions'])
    engine, sessions, store = library('baseline')
    with sessions() as session:
        names = {v.id: Path(v.file_path).name for v in session.scalars(select(EvidenceVersion))}
        version = session.get(EvidenceVersion, next(iter(allowed)))
        scope = QueryScope.for_documents([document_id_for(version.source_id, version.file_path)])
    prior_reads = [r for r in prior['audit']['reads'] if r['kind'] == 'identity_opening' and r['version'] not in allowed]
    assert sum(len(r['chunks']) for r in prior_reads) == 64
    gw = RecordedGateway([c['output'] for c in prior['audit']['model_calls']])
    service = QueryService(engine=engine, table=None, gateway=gw, resolver=EvidenceResolver(sessions),
                           settings=Settings(**prior['settings'], data_dir=WORK / 'baseline/lib'))
    # Freeze the already-recorded retrieval set. No new embedding calls.
    ids = list(dict.fromkeys(c for r in prior['audit']['reads'] if r['kind'] == 'resolved' for c in r['chunks']))
    service._hybrid_ranked = lambda *args, **kwargs: [RankedChunk(c, 1 / (i + 1)) for i, c in enumerate(ids)]
    seen = []
    original = identity_first._openings
    def openings(engine, ids, count):
        result = original(engine, ids, count)
        seen.extend(result)
        assert set(result) <= allowed
        return result
    identity_first._openings = openings
    @event.listens_for(engine, 'before_cursor_execute')
    def check_body_reads(conn, cursor, statement, params, context, many):
        # The previously leaking SQL call must not even request denied versions.
        if 'SELECT c.evidence_version_id, c.id, c.text' in statement:
            assert not any(v in params for v in names if v not in allowed)
    try:
        result = service.ask(prior['question'], mode=QueryMode.FAST, scope=scope)
    finally:
        identity_first._openings = original
    assert result.abstained
    assert gw.inputs
    assert set(seen) <= allowed
    for denied in set(names) - allowed:
        assert names[denied] not in json.dumps(gw.inputs)
    print(json.dumps({'replay': 'baseline-q26', 'historical_denied_chunks': 64,
                      'historical_denied_documents': sorted({names[r['version']] for r in prior_reads}),
                      'new_denied_opening_reads': 0, 'recorded_model_outputs_consumed': len(gw.inputs),
                      'result': 'scoped abstention'}, indent=2))


def replay_wrong_id():
    prior = recorded('simplified', 'q28')
    engine, sessions, store = library('simplified')
    tables = TableEngine(sessions, store, row_context=True)
    with evidence_scope(prior['allowed_versions']):
        records = tables.records(prior['allowed_versions'])
        ids = list(dict.fromkeys(c for r in prior['audit']['reads'] if r['kind'] == 'resolved' for c in r['chunks']))
        cat = bound.catalog(records, prior['question'], ids)
        proposal = json.loads(prior['audit']['model_calls'][0]['output'])
        try:
            bound.bind(proposal, cat, prior['question'])
        except Refusal as refusal:
            assert refusal.code == 'entity_unresolved', refusal.to_record()
            print(json.dumps({'replay': 'simplified-q28-recorded-ID-proposal', 'result': refusal.to_record()}))
        else:
            raise AssertionError('unrelated row ID was accepted')


def replay_correct_tables():
    engine, sessions, store = library('baseline')
    for case in ('q13', 'q15', 'q17', 'q18'):
        prior = recorded('baseline', case)
        expected = prior['table_query']
        assert expected['status'] == 'answered'
        ids = list(dict.fromkeys(c for r in prior['audit']['reads'] if r['kind'] == 'resolved' for c in r['chunks']))
        raw = expected['plan_raw']
        gw = RecordedGateway([raw])
        with evidence_scope(prior['allowed_versions']):
            outcome = TableQuery(TableEngine(sessions, store, row_context=True), gw,
                                 wide_superlatives=True, numeric_contract=True).run(
                prior['question'], prior['allowed_versions'], ids,
                named_version_ids=prior['allowed_versions'])
        assert outcome.status == 'answered', (case, outcome.record)
        assert outcome.record['result'] == expected['result'], (case, outcome.record)
        assert outcome.record['operands'] == expected['operands'], case
        print(json.dumps({'replay': f'baseline-{case}', 'result': 'unchanged result and operands'}))


if __name__ == '__main__':
    replay_scope()
    replay_wrong_id()
    replay_correct_tables()
