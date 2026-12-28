import { useCallback, useEffect, useState } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { Documents, LibraryInfo } from '../ipc/contract.ts';
import { shown, typeName, type Sort } from '../state/library.ts';
import { MAX_CHOSEN, type Chosen } from '../state/store.ts';
import { ENDED, ENDINGS, type Import } from './useImport.ts';

const PAGE = 100; // rows drawn at a time

interface Props { ready: boolean; busy: boolean; selected: Chosen[]; importing: Import; onChoose: (d: Chosen) => void; onList: (ids: string[]) => void; onRemoved: () => void }

export function LibraryPanel({ ready, busy, selected, importing, onChoose, onList, onRemoved }: Props) {
  const [list, setList] = useState<Documents | null>(null);
  const [error, setError] = useState('');
  const [problem, setProblem] = useState('');
  const [removing, setRemoving] = useState('');
  const [search, setSearch] = useState('');
  const [sort, setSort] = useState<Sort>('recent');
  const { id: importId, progress, running } = importing;

  const [most, setMost] = useState(PAGE);
  const [folder, setFolder] = useState<LibraryInfo | null>(null);
  useEffect(() => { bridge.libraryInfo().then(setFolder, () => setFolder(null)); }, [progress && ENDED.includes(progress.state)]);

  // Every page is read, so that search and sort cover the whole library.
  const load = useCallback(async () => {
    try {
      const first = await bridge.documents();
      let documents = first.documents;
      setList({ ...first, documents });
      setError('');
      for (let next = first; next.documents.length && documents.length < first.total;) {
        next = await bridge.documents(documents.length);
        documents = [...documents, ...next.documents];
        setList({ total: first.total, documents });
      }
      // A partial list says nothing about the documents beyond it.
      if (documents.length >= first.total) onList(documents.map(x => x.document_id));
    } catch (e) { setError(String(e)); }
  }, [onList]);
  useEffect(() => { void load(); }, [load, progress && ENDED.includes(progress.state)]);

  const remove = async (id: string) => {
    setRemoving(id);
    setProblem('');
    try {
      if ((await bridge.removeDocument(id)).removed) { load(); onRemoved(); }
    } catch (e) { setProblem(String(e)); load(); }
    setRemoving('');
  };
  const full = selected.length >= MAX_CHOSEN;
  const visible = list ? shown(list.documents, search, sort) : [];
  const failures = progress?.files.filter(f => ['failed', 'rejected', 'skipped'].includes(f.state)) ?? [];

  return (
    <>
      <div className="buttons section">
        <button className="primary" onClick={() => importing.add()} disabled={!ready || importing.choosing || running}>Add documents</button>
        <button className="secondary" onClick={() => importing.add(true)} disabled={!ready || importing.choosing || running}>Add a folder</button>
        {folder?.exists && <button className="secondary" onClick={() => bridge.libraryOpen().catch(e => setProblem(String(e)))} data-tip={folder.folder}>Open library folder</button>}
        <p className="small">Or drag files and folders onto the window. PDF, Word, Excel, PowerPoint, CSV, text, web pages and email files; up to 200 at a time.</p>
      </div>
      {(problem || importing.problem) && <p role="alert">{problem || importing.problem}</p>}
      {importId && <div className="item" role="status">
        <div className="row"><strong>{progress && ENDED.includes(progress.state) ? ENDINGS[progress.state] : 'Adding documents…'}</strong>
          {running ? <button className="secondary" onClick={importing.stop}>Stop adding</button> : <button className="secondary" onClick={importing.dismiss}>Close</button>}</div>
        {progress && <>
          <progress max={Math.max(1, progress.total)} value={progress.done} aria-label="Documents added" />
          <p>{progress.done} of {progress.total} files</p>
        </>}
        {progress?.message && <p>{progress.message}</p>}
        {failures.map((f, i) => <p key={i}>{f.name}: {f.message ?? f.state}</p>)}
      </div>}
      {error && <p role="alert">{error}</p>}
      {!list && !error && <p>Loading…</p>}
      {list && list.documents.length > 0 && <>
        <div className="findrow">
          <input className="search" type="search" value={search} onChange={e => setSearch(e.target.value)} placeholder="Search documents" aria-label="Search documents" />
          <select value={sort} onChange={e => setSort(e.target.value as Sort)} aria-label="Sort documents">
            <option value="recent">As listed</option>
            <option value="name">By name</option>
            <option value="type">By type</option>
          </select>
        </div>
        <p className="small" role="status">
          {selected.length ? `${selected.length} ticked: questions use only those.` : 'Tick documents to ask only about them. With none ticked, every document is searched.'}
          {full && ` You can tick at most ${MAX_CHOSEN}.`}
          {busy && ' Remove is available when the current answer is finished.'}
        </p>
      </>}
      {visible.length > 0 && (
        <table className="data documents">
          <thead><tr><th scope="col"><span className="sr-only">Ask only about</span></th><th scope="col">Name</th><th scope="col">Type</th><th scope="col">Added from</th><th scope="col"><span className="sr-only">Remove</span></th></tr></thead>
          <tbody>{visible.slice(0, most).map(d => {
            const ticked = selected.some(c => c.id === d.document_id);
            return (
              <tr key={d.document_id} className={ticked ? 'ticked' : undefined}>
                <td className="tick"><label><input type="checkbox" aria-label={`Ask only about ${d.name}`} checked={ticked} disabled={full && !ticked} onChange={() => onChoose({ id: d.document_id, name: d.name })} /></label></td>
                <td className="docname">{d.name}</td>
                <td className="kind">{typeName(d.file_type)}</td>
                <td className="kind">{d.source_name}</td>
                <td className="num"><button className="secondary" aria-label={`Remove ${d.name}`} disabled={!ready || busy || removing !== ''} onClick={() => remove(d.document_id)}>{removing === d.document_id ? 'Removing…' : 'Remove…'}</button></td>
              </tr>
            );
          })}</tbody>
        </table>
      )}
      {list && list.documents.length > 0 && !visible.length && <p className="empty item">Nothing matches “{search}”.</p>}
      {visible.length > most && <div className="buttons"><button className="secondary" onClick={() => setMost(m => m + PAGE)}>Show more ({visible.length - most} left)</button></div>}
      {list && list.total > list.documents.length && <p className="small" role="status">Read {list.documents.length} of {list.total} documents so far.</p>}
      {list && !list.documents.length && <p className="empty item">No documents yet. Add some, then ask about them in the chat.</p>}
    </>
  );
}
