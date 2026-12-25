import { useEffect, useRef } from 'react';
import { citationNames, citationNotes, statusLabel, type Turn } from '../state/store.ts';
import type { ActionView, Proposal } from '../ipc/contract.ts';
import { ProposalCard } from './ProposalCard.tsx';
import { ActionPreview } from './ActionPreview.tsx';
import type { Confirmation } from './SecureConfirmationBridge.ts';

export function ConversationWorkspace({ turns, actions, proposals, confirmation, onEvidence }: { turns: Turn[]; actions: ActionView[]; proposals: Proposal[]; confirmation: Confirmation; onEvidence: (taskId: string, chunkId: string) => void }) {
  const end = useRef<HTMLDivElement>(null);
  const last = turns.at(-1);
  useEffect(() => { end.current?.scrollIntoView({ block: 'end' }); }, [turns.length, last?.answer, last?.stages.length, actions.length, proposals.length]);
  if (!turns.length) return <p className="empty item">Nothing has been asked in this conversation yet.</p>;
  return (
    <>
      {turns.map(t => (
        <article className="turn" key={t.requestId}>
          <p className="said">{t.question}</p>
          {t.stages.length > 0 && !t.done && <ul className="stages">{t.stages.map((s, i) => <li key={i} className={i === t.stages.length - 1 ? 'now' : ''}>{i === t.stages.length - 1 ? '…' : '✓'} {s}</li>)}</ul>}
          {t.answer && <div className="answer" aria-live="polite">{t.answer}</div>}
          {t.grounding === 'web' && t.done && (
            <div className="status">Looked up on the internet.{t.citations.map(c => <div key={c.label} className="passage">{c.label} {c.source_display_name}</div>)}</div>
          )}
          {t.grounding !== 'web' && t.citations.length > 0 && (
            <div>{citationNames(t.citations).map((name, i) => (
              <button key={i} className="citation" disabled={!t.taskId} title={t.taskId ? 'Open the cited passage' : 'The passage can no longer be opened'}
                onClick={() => t.taskId && onEvidence(t.taskId, t.citations[i].chunk_id)}>{name}</button>
            ))}</div>
          )}
          {citationNotes(t.citations).map(note => <div className="status" key={note}>{note}</div>)}
          {t.done && t.grounding === 'model' && t.status === 'answered' && <div className="status">General answer from the model, not checked against your documents.</div>}
          {statusLabel(t) !== '' && <div className={`status outcome-${t.outcome ?? 'none'}`} role="status" data-outcome={t.outcome ?? ''}>{statusLabel(t)}</div>}
          {t.details.length > 0 && <ul className="small">{t.details.map(line => <li key={line}>{line}</li>)}</ul>}
        </article>
      ))}
      {actions.length > 0 && <div className="section"><div className="section-title">Actions in this conversation</div>{actions.map(a => <ActionPreview key={a.id} action={a} confirmation={confirmation} />)}</div>}
      {proposals.map(p => <ProposalCard key={p.id} proposal={p} confirmation={confirmation} />)}
      {confirmation.note && !actions.some(a => a.id === confirmation.note?.id) && <p role="status" className="small">{confirmation.note.text}</p>}
      <div ref={end} />
    </>
  );
}
