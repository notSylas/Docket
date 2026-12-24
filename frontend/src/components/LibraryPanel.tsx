import { useCallback, useEffect, useState } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { Documents, ImportStatus } from '../ipc/contract.ts';
import type { Chosen } from '../state/store.ts';

const ENDED = ['succeeded', 'partial', 'failed', 'cancelled'];
const ENDINGS: Record<string, string> = { succeeded: 'Added.', partial: 'Some files were not added.', failed: 'Nothing was added.', cancelled: 'Stopped.' };
const WORKING = 'Adding documents';

interface Props { ready: boolean; busy: boolean; selected: Chosen[]; onChoose: (d: Chosen) => void; onList: (ids: string[]) => void; onRemoved: () => void }

export function LibraryPanel({ ready, busy, selected, onChoose, onList, onRemoved }: Props) {
  const [list, setList] = useState<Documents | null>(null);
  const [error, setError] = useState('');
  const [problem, setProblem] = useState('');
  const [choosing, setChoosing] = useState(false);
  const [removing, setRemoving] = useState('');
  // The running import outlives this panel: the daemon keeps it, and the window remembers which one it was.
  const [importId, setImportId] = useState(() => sessionStorage.getItem('docket.import'));
  const [progress, setProgress] = useState<ImportStatus | null>(null);

  const load = useCallback(() => {
    bridge.documents().then(d => {
      setList(d);
      setError('');
      // A partial page says nothing about the documents beyond it.
      if (d.total <= d.documents.length) onList(d.documents.map(x => x.document_id));
    }, e => setError(String(e)));
  }, [onList]);
  useEffect(load, [load]);

  useEffect(() => {
    if (!importId) return;
    let timer = 0, live = true;
    const poll = async () => {
      try {
        const next = await bridge.importStatus(importId);
        if (!live) return;
        setProgress(next);
        if (ENDED.includes(next.state)) { sessionStorage.removeItem('docket.import'); load(); return; }
        timer = window.setTimeout(poll, 700);
      } catch (e) {
        if (!live) return;
        sessionStorage.removeItem('docket.import');
        setImportId(null);
        setProblem(String(e));
      }
    };
    poll();
    return () => { live = false; clearTimeout(timer); };
  }, [importId, load]);

  const add = async () => {
    setChoosing(true);
    setProblem('');
    try {
      const started = await bridge.importChoose();
      if (started.import_id) {
        sessionStorage.setItem('docket.import', started.import_id);
        setProgress(null);
        setImportId(started.import_id);
      }
    } catch (e) { setProblem(String(e)); }
    setChoosing(false);
  };
  const remove = async (id: string) => {
    setRemoving(id);
    setProblem('');
    try {
      if ((await bridge.removeDocument(id)).removed) { load(); onRemoved(); }
    } catch (e) { setProblem(String(e)); load(); }
    setRemoving('');
  };
  const running = importId !== null && !(progress && ENDED.includes(progress.state));

  return (
    <>
      <div className="buttons section"><button className="secondary" onClick={add} disabled={!ready || choosing || running}>Add documents</button></div>
      {problem && <p role="alert">{problem}</p>}
      {importId && <div className="item" role="status">
        <strong>{progress && ENDED.includes(progress.state) ? ENDINGS[progress.state] : WORKING}</strong>
        {progress && <p>{progress.done} of {progress.total} files</p>}
        {progress?.message && <p>{progress.message}</p>}
        {progress?.files.filter(f => ['failed', 'rejected', 'skipped'].includes(f.state)).map((f, i) => <p key={i}>{f.name}: {f.message ?? f.state}</p>)}
        {running && <div className="buttons"><button className="secondary" onClick={() => bridge.importCancel(importId).catch(e => setProblem(String(e)))}>Stop adding</button></div>}
      </div>}
      {error && <p role="alert">{error}</p>}
      {!list && !error && <p>Loading…</p>}
      {list && list.documents.length > 0 && <p className="small">Tick documents to ask only about them. With none ticked, every document is searched.</p>}
      {list?.documents.map(d => (
        <div className="item" key={d.document_id}>
          <div className="row">
            <label className="choose"><input type="checkbox" checked={selected.some(c => c.id === d.document_id)} onChange={() => onChoose({ id: d.document_id, name: d.name })} /><strong>{d.name}</strong></label>
            <button className="secondary" aria-label={`Remove ${d.name}`} disabled={!ready || busy || removing !== ''} onClick={() => remove(d.document_id)}>{removing === d.document_id ? 'Removing…' : 'Remove…'}</button>
          </div>
          <p>{d.source_name} · {d.file_type}</p>
        </div>
      ))}
      {list && list.total > list.documents.length && <p className="small">Showing {list.documents.length} of {list.total} documents.</p>}
      {list && !list.documents.length && <p className="empty item">No documents yet.</p>}
    </>
  );
}
