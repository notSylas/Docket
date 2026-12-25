import { useEffect, useRef } from 'react';
import { citationNames, citationNotes, statusLabel, type Turn } from '../state/store.ts';
import type { ActionView, Proposal } from '../ipc/contract.ts';
import { ProposalCard } from './ProposalCard.tsx';
import { ActionPreview } from './ActionPreview.tsx';
import { Dots } from './Dots.tsx';
import { Answer } from './Answer.tsx';
import type { Confirmation } from './SecureConfirmationBridge.ts';

// What a model says when a question needs something it cannot know.
const NO_LIVE_DATA = /real[- ]time|live (data|information|weather|updates)|(can(no|')t|unable to) (browse|access the internet)|(don't|do not) have (access|the ability to access)/i;

export function ConversationWorkspace({ turns, actions, proposals, confirmation, onEvidence, onRetry, onLookup }: { onRetry: (question: string) => void; onLookup?: (question: string) => void; turns: Turn[]; actions: ActionView[]; proposals: Proposal[]; confirmation: Confirmation; onEvidence: (taskId: string, chunkId: string) => void }) {
  const end = useRef<HTMLDivElement>(null);
  const last = turns.at(-1);
  useEffect(() => { end.current?.scrollIntoView({ block: 'end' }); }, [turns.length, last?.answer, last?.stages.length, actions.length, proposals.length]);
  // Words fade in only for an answer that arrives now, never for history being shown again.
  const before = useRef<string[]>([]), pending = useRef(new Set<string>()), arrived = useRef(new Set<string>());
  const ids = before.current;
  for (const t of turns) if (!t.done) pending.current.add(t.requestId); else if (pending.current.has(t.requestId)) arrived.current.add(t.requestId);
  if (last?.done && ids.length > 0 && turns.length === ids.length + 1 && ids.every((id, i) => turns[i].requestId === id)) arrived.current.add(last.requestId);
  useEffect(() => { before.current = turns.map(t => t.requestId); }, [turns]);
  // What waits only for a confirmation is said once, on its card.
  const waiting = (t: Turn) => t.status === 'needs_clarification' && proposals.some(p => t.answer.trim().startsWith(p.asks.trim()));
  if (!turns.length) return <p className="empty item">Nothing has been asked in this conversation yet.</p>;
  return (
    <>
      {turns.map(t => (
        <article className="turn" key={t.requestId}>
          <p className="said">{t.question}</p>
          {t.stages.length > 0 && !t.done && <ul className="stages">{t.stages.map((s, i) => <li key={i} className={i === t.stages.length - 1 ? 'now' : ''}>{i === t.stages.length - 1 ? <Dots order={s.includes('internet') ? 'diagonal' : 'ring'} /> : '✓'} {s}</li>)}</ul>}
          {t.answer && !(t === last && waiting(t)) && <Answer text={t.answer} arriving={arrived.current.has(t.requestId)} failed={t.outcome === 'infrastructure_failure'} />}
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
          {t.done && t.grounding === 'model' && t.status === 'answered' && <div className="status"><span className="tag" tabIndex={0} data-tip="From the model itself, not checked against your documents">General answer</span></div>}
          {t === last && t.done && onLookup && t.grounding === 'model' && NO_LIVE_DATA.test(t.answer) && (
            <div className="fix"><button onClick={() => onLookup(t.question)} data-tip="The words of your question go to search engines">Turn on internet lookup and ask again</button></div>
          )}
          {t === last && t.done && (t.status === 'failed' || t.outcome === 'infrastructure_failure') && <div className="fix"><button onClick={() => onRetry(t.question)}>Try again</button></div>}
          {statusLabel(t) !== '' && !(t === last && waiting(t)) && <div className={`status outcome-${t.outcome ?? 'none'}`} role="status" data-outcome={t.outcome ?? ''}>{statusLabel(t)}</div>}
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
