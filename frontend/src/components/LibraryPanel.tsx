import { useCallback, useEffect, useState } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { Documents, LibraryInfo } from '../ipc/contract.ts';
import { shown, typeName, type Sort } from '../state/library.ts';
import { MAX_CHOSEN, type Chosen } from '../state/store.ts';
import { ENDED, ENDINGS, type Import } from './useImport.ts';
import { CloseIcon, SearchIcon, StampIcon } from './icons.tsx';

const PAGE = 100; // rows drawn at a time

interface Props { ready: boolean; busy: boolean; selected: Chosen[]; importing: Import; onChoose: (d: Chosen) => void; onOnly: (d: Chosen) => void; onAll: () => void; onList: (ids: string[]) => void; onRemoved: () => void }

export function LibraryPanel({ ready, busy, selected, importing, onChoose, onOnly, onAll, onList, onRemoved }: Props) {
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

  const done = !!progress && ENDED.includes(progress.state);
  return (
    <>
      <div className="head">
        <p className="lead">{list ? `${list.total} ${list.total === 1 ? 'document' : 'documents'}. ` : ''}Drag files onto the window to add them. PDF, Word, Excel, PowerPoint, CSV, text, web pages and email; up to 200 at a time.</p>
        <div className="buttons">
          <button className="primary" onClick={() => importing.add()} disabled={!ready || importing.choosing || running}>Add files</button>
          <button className="secondary" onClick={() => importing.add(true)} disabled={!ready || importing.choosing || running}>Add a folder</button>
          {folder?.exists && <button className="quiet" onClick={() => bridge.libraryOpen().catch(e => setProblem(String(e)))} data-tip={folder.folder}>Open folder</button>}
        </div>
      </div>
      {(problem || importing.problem) && <p role="alert">{problem || importing.problem}</p>}
      {importId && <div className="item importcard" role="status">
        {done && failures.length > 0 && <p className="stamp bad"><StampIcon tone="bad" />{failures.length === 1 ? '1 file could not be read' : `${failures.length} files could not be read`}</p>}
        <div className="row">
          <strong>{done ? ENDINGS[progress!.state] : progress ? `Adding documents · ${progress.done} of ${progress.total}` : 'Adding documents…'}</strong>
          <span className="pair">
            {done && failures.length > 0 && <button className="secondary" onClick={() => { importing.dismiss(); void importing.add(); }} disabled={importing.choosing}>Choose the file again</button>}
            {running ? <button className="quiet" onClick={importing.stop}>Stop adding</button> : <button className="quiet" onClick={importing.dismiss}>Dismiss</button>}
          </span>
        </div>
        {progress && !done && <progress max={Math.max(1, progress.total)} value={progress.done} aria-label="Documents added" />}
        {progress?.message && <p>{progress.message}</p>}
        {failures.map((f, i) => <p key={i}>{f.name}: {f.message ?? f.state}</p>)}
      </div>}
      {error && <p role="alert">{error}</p>}
      {!list && !error && <p>Loading…</p>}
      {list && list.documents.length > 0 && <>
        <div className="findrow">
          <label className="findbox"><SearchIcon /><input type="search" value={search} onChange={e => setSearch(e.target.value)} placeholder="Search documents" aria-label="Search documents" /></label>
          <select value={sort} onChange={e => setSort(e.target.value as Sort)} aria-label="Sort documents">
            <option value="recent">As listed</option>
            <option value="name">By name</option>
            <option value="type">By type</option>
          </select>
        </div>
        <div className="chosen" role="status">
          {selected.length > 0 && <span className="only"><span>{selected.length === 1 ? `Only: ${selected[0].name}` : `Only: ${selected.length} documents`}</span><button type="button" onClick={onAll} aria-label="Search all documents"><CloseIcon /></button></span>}
          <span className="small">
            {selected.length ? `Questions use only ${selected.length === 1 ? 'this' : 'these'}.` : 'Tick documents to ask only about them. With none ticked, every document is searched.'}
            {full && ` You can tick at most ${MAX_CHOSEN}.`}
            {busy && ' Remove is available when the current answer is finished.'}
          </span>
        </div>
      </>}
      {visible.length > 0 && (
        <table className="data documents">
          <thead><tr><th scope="col"><span className="sr-only">Ask only about</span></th><th scope="col">Name</th><th scope="col">Type</th><th scope="col">Added from</th><th scope="col"><span className="sr-only">Actions</span></th></tr></thead>
          <tbody>{visible.slice(0, most).map(d => {
            const ticked = selected.some(c => c.id === d.document_id);
            const chosen = { id: d.document_id, name: d.name };
            return (
              // The whole row ticks the box; its own buttons do only what they say.
              <tr key={d.document_id} className={ticked ? 'ticked' : undefined} onClick={e => { if (!(e.target as Element).closest('button,input,label') && (ticked || !full)) onChoose(chosen); }}>
                <td className="tick"><label><input type="checkbox" aria-label={`Ask only about ${d.name}`} checked={ticked} disabled={full && !ticked} onChange={() => onChoose(chosen)} /></label></td>
                <td className="docname">{d.name}</td>
                <td className="kind">{typeName(d.file_type)}</td>
                <td className="kind">{d.source_name}</td>
                <td className="rowacts"><span>
                  <button className="secondary" aria-label={`Ask only about ${d.name}`} disabled={busy} onClick={() => onOnly(chosen)}>Ask only this</button>
                  <button className="quiet" aria-label={`Remove ${d.name}`} disabled={!ready || busy || removing !== ''} onClick={() => remove(d.document_id)}>{removing === d.document_id ? 'Removing…' : 'Remove…'}</button>
                </span></td>
              </tr>
            );
          })}</tbody>
        </table>
      )}
      {list && list.documents.length > 0 && !visible.length && <p className="empty item">Nothing matches “{search}”.</p>}
      {visible.length > most && <div className="buttons"><button className="secondary" onClick={() => setMost(m => m + PAGE)}>Show more ({visible.length - most} left)</button></div>}
      {list && list.total > list.documents.length && <p className="small" role="status">Read {list.documents.length} of {list.total} documents so far.</p>}
      {list && !list.documents.length && <p className="empty item">No documents yet. Add some, then ask about them on the desk.</p>}
    </>
  );
}
