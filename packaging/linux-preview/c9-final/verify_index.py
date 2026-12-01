"""Check indexed evidence and exact SQLite/FTS/LanceDB identity on synthetic data."""
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import lancedb
from docket.infra.index.context import index_text_for_chunk


def digest(path):
    with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()


def inspect(data, fixtures):
    con=sqlite3.connect(f'file:{data}/docket.sqlite3?mode=ro',uri=True)
    con.row_factory=sqlite3.Row
    assert con.execute('pragma integrity_check').fetchone()[0]=='ok'
    assert not con.execute('pragma foreign_key_check').fetchall()
    versions=[dict(r) for r in con.execute('select id,source_id,file_path,content_hash,status,failure_reason from evidence_versions order by file_path')]
    assert len(versions)==7,versions
    assert all(v['status']=='READY' and not v['failure_reason'] for v in versions),versions
    chunks=[dict(r) for r in con.execute('select id,source_id,evidence_version_id,text,content_hash,page_start,page_end,provisional from chunks order by id')]
    fts=[dict(r) for r in con.execute('select chunk_id,source_id,evidence_version_id,text from fts_chunks order by chunk_id')]
    vectors=lancedb.connect(str(data/'lancedb')).open_table('chunks').to_arrow().to_pylist()
    assert len(chunks)>0 and len(chunks)==len(fts)==len(vectors)
    assert {c['id'] for c in chunks}=={r['chunk_id'] for r in fts}=={r['chunk_id'] for r in vectors}
    byid={c['id']:c for c in chunks}
    metadata={r['id']:dict(r) for r in con.execute('select c.id,c.heading,u.locator_json,v.file_path from chunks c join evidence_units u on c.evidence_unit_id=u.id join evidence_versions v on c.evidence_version_id=v.id')}
    for label,rows in [('fts',fts),('vector',vectors)]:
        for row in rows:
            c=byid[row['chunk_id']]
            assert c['source_id']==row['source_id'] and c['evidence_version_id']==row['evidence_version_id']
            info=metadata[c['id']]
            expected=index_text_for_chunk(info['file_path'],info['locator_json'],info['heading'],c['text']) if label=='fts' else c['text']
            assert row['text']==expected,(label,c['id'])
    assert all(not c['provisional'] for c in chunks)
    pdf=[]
    for v in versions:
        name=Path(v['file_path']).name
        assert digest(fixtures/name)==v['content_hash']
        original=data/'evidence_store/objects'/v['content_hash'][:2]/v['content_hash']
        assert digest(original)==v['content_hash']
        owned=[c for c in chunks if c['evidence_version_id']==v['id']]
        assert owned,(name,v)
        if name.endswith('.pdf'):
            text=' '.join(c['text'] for c in owned)
            expected='4471' if name=='scanned.pdf' else 'Acme'
            assert expected in text,(name,text)
            assert all(c['page_end']==1 and c['page_start'] in (None,1) for c in owned)
            pdf.append({'file':name,'content_hash':v['content_hash'],'version_id':v['id'],'chunks':[{'id':c['id'],'text':c['text'],'page_start':c['page_start'],'page_end':c['page_end']} for c in owned]})
    failures=con.execute("select count(*) from ingestion_file_results where failure_reason is not null or outcome='failed'").fetchone()[0]
    assert failures==0
    con.close()
    vector_identities=sorted((r['chunk_id'],r['evidence_version_id'],hashlib.sha256(json.dumps(r['vector']).encode()).hexdigest()) for r in vectors)
    return {'ready_versions':len(versions),'sqlite_chunks':len(chunks),'fts_records':len(fts),'lancedb_vectors':len(vectors),'vector_dimensions':sorted(set(len(r['vector']) for r in vectors)),'failed_files':failures,'source_hashes_and_stored_originals':'verified for all seven','pdf_evidence':pdf,'chunk_ids':sorted(byid),'vector_identities':vector_identities,'chunking_manifest':json.loads((data/'index_manifest.json').read_text())}


if __name__=='__main__':
    result=inspect(Path(sys.argv[1]),Path(sys.argv[2]))
    Path(sys.argv[3]).write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2))
