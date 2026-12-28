import { useEffect, useRef, useState } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { Evidence, Passage } from '../ipc/contract.ts';
import { present } from './passage.ts';
import { BackIcon } from './icons.tsx';
import { Folder } from './Folder.tsx';

export function EvidencePanel({ taskId, chunkId, chunks, onChunk, onBack }: { taskId: string; chunkId: string; chunks: string[]; onChunk: (id: string) => void; onBack: () => void }) {
  const cited = useRef<HTMLDivElement>(null);
  const at = chunks.indexOf(chunkId);
  const [evidence, setEvidence] = useState<Evidence | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let live = true;
    setEvidence(null);
    setError('');
    bridge.evidence(taskId, chunkId).then(e => live && setEvidence(e), e => live && setError(String(e)));
    return () => { live = false; };
  }, [taskId, chunkId]);
  // Long surrounding text must not leave the cited words below the fold.
  useEffect(() => { cited.current?.querySelector('mark')?.scrollIntoView({ block: 'center' }); }, [evidence]);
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
  const found = evidence?.passage;
  return (
    <div className="source">
      <button type="button" className="back" onClick={onBack}><BackIcon />Back to the answer</button>
      <div className="source-at">
        <span>{chunks.length > 1 ? `Cited passage ${at + 1} of ${chunks.length}` : 'Cited passage'}</span>
        {chunks.length > 1 && <span className="pair steps">
          <button type="button" disabled={at <= 0} onClick={() => onChunk(chunks[at - 1])}>Previous</button>
          <button type="button" disabled={at < 0 || at >= chunks.length - 1} onClick={() => onChunk(chunks[at + 1])}>Next</button>
        </span>}
      </div>
      {error && <p role="alert">{error}</p>}
      {!error && !evidence && <p>Opening the source…</p>}
      {evidence && !found && <p role="alert">{evidence.message ?? 'The passage is no longer available.'}</p>}
      {found && (
        <div className="sheet">
          <div className="ftab"><Folder /><span>{found.source_display_name}</span></div>
          <article className="paper">
            {found.heading && <h3>{found.heading}</h3>}
            {(found.page_start || found.location) && <div className="from">{found.page_start ? `Page ${found.page_start}` : found.location}</div>}
            {evidence!.context_before?.map(p => passage(p, true))}
            <div ref={cited}>{passage(found, false)}</div>
            {evidence!.context_after?.map(p => passage(p, true))}
          </article>
        </div>
      )}
      {evidence?.notice && <p className="small">{evidence.notice}</p>}
    </div>
  );
}
