import { useCallback, useEffect, useState } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { Documents, ImportStatus } from '../ipc/contract.ts';

const ENDED = ['succeeded', 'partial', 'failed', 'cancelled'];
const ENDINGS: Record<string, string> = { succeeded: 'Added.', partial: 'Some files were not added.', failed: 'Nothing was added.', cancelled: 'Stopped.' };
const WORKING = 'Adding documents';

export function LibraryPanel({ ready }: { ready: boolean }) {
  const [list, setList] = useState<Documents | null>(null);
  const [error, setError] = useState('');
  const [problem, setProblem] = useState('');
  const [choosing, setChoosing] = useState(false);
  // The running import outlives this panel: the daemon keeps it, and the window remembers which one it was.
  const [importId, setImportId] = useState(() => sessionStorage.getItem('docket.import'));
  const [progress, setProgress] = useState<ImportStatus | null>(null);

  const load = useCallback(() => { bridge.documents().then(d => { setList(d); setError(''); }, e => setError(String(e))); }, []);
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
      {list?.documents.map(d => <div className="item" key={d.document_id}><strong>{d.name}</strong><p>{d.source_name} · {d.file_type}</p></div>)}
      {list && !list.documents.length && <p className="empty item">No documents yet.</p>}
      <p className="small">Removing documents is not available in this window yet.</p>
    </>
  );
}
