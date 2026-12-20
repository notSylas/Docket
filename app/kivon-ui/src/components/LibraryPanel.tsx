import { useEffect, useState } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { Documents } from '../ipc/contract.ts';

export function LibraryPanel() {
  const [list, setList] = useState<Documents | null>(null);
  const [error, setError] = useState('');
  useEffect(() => { bridge.documents().then(setList, e => setError(String(e))); }, []);
  return (
    <>
      {error && <p role="alert">{error}</p>}
      {!list && !error && <p>Loading…</p>}
      {list?.documents.map(d => <div className="item" key={d.document_id}><strong>{d.name}</strong><p>{d.source_name} · {d.file_type}</p></div>)}
      {list && !list.documents.length && <p className="empty item">No documents yet.</p>}
      <p className="small">Importing and removing documents is not available in this window yet.</p>
    </>
  );
}
