import { useEffect, useState } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { Evidence, Passage } from '../ipc/contract.ts';
import { present } from './passage.ts';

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
  // Presentation only: every piece is rendered as text, and the stored passage is left as it is.
  const passage = (p: Passage, context: boolean) => (
    <div key={p.chunk_id} className={`passageblock${context ? ' context' : ''}`}>
      {present(p.text, p.source_display_name, [p.heading, evidence?.passage?.heading]).map((part, i) => {
        if (part.heading && i === 0 && part.text === evidence?.passage?.heading) return null; // already the title above
        const text = context ? part.text : <mark>{part.text}</mark>;
        return part.heading ? <h4 key={i}>{text}</h4> : <p key={i} className="passage">{text}</p>;
      })}
    </div>
  );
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
          {passage(evidence.passage, false)}
          {evidence.context_after?.map(p => passage(p, true))}
        </div>
      )}
      {evidence?.notice && <p className="small">{evidence.notice}</p>}
      <button className="primary" onClick={onBack}>Back to conversation</button>
    </>
  );
}
