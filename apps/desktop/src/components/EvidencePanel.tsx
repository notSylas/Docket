import { useEffect, useState } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { Evidence, Passage } from '../ipc/contract.ts';

export function EvidencePanel({ taskId, chunkId, onBack }: { taskId: string; chunkId: string; onBack: () => void }) {
  const [evidence, setEvidence] = useState<Evidence | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let live = true;
    setEvidence(null);
    setError('');
    bridge.evidence(taskId, chunkId).then(e => live && setEvidence(e), e => live && setError(String(e)));
    return () => { live = false; };
  }, [taskId, chunkId]);
  const passage = (p: Passage, context: boolean) => <p key={p.chunk_id} className={`passage${context ? ' context' : ''}`}>{p.text}</p>;
  return (
    <>
      <div className="eyebrow">Cited passage</div>
      {error && <p role="alert">{error}</p>}
      {!error && !evidence && <p>Opening the source…</p>}
      {evidence && !evidence.passage && <p role="alert">{evidence.message ?? 'The passage is no longer available.'}</p>}
      {evidence?.passage && (
        <div className="document">
          <div className="eyebrow">{[evidence.passage.source_display_name, evidence.passage.page_start ? `Page ${evidence.passage.page_start}` : evidence.passage.location].filter(Boolean).join(' · ')}</div>
          {evidence.passage.heading && <h3>{evidence.passage.heading}</h3>}
          {evidence.context_before?.map(p => passage(p, true))}
          <p className="passage"><mark>{evidence.passage.text}</mark></p>
          {evidence.context_after?.map(p => passage(p, true))}
        </div>
      )}
      {evidence?.notice && <p className="small">{evidence.notice}</p>}
      <button className="primary" onClick={onBack}>Back to conversation</button>
    </>
  );
}
