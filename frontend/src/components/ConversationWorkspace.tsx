import { useEffect, useRef, useState } from 'react';
import { citationNames, citationNotes, statusLabel, type Turn } from '../state/store.ts';
import { friendlyWhen } from '../state/when.ts';
import type { ActionView, Proposal } from '../ipc/contract.ts';
import { ProposalCard } from './ProposalCard.tsx';
import { ActionPreview } from './ActionPreview.tsx';
import { Dots } from './Dots.tsx';
import { Elapsed } from './Elapsed.tsx';
import { Answer } from './Answer.tsx';
import { CopyIcon, EditIcon, RetryIcon } from './icons.tsx';
import type { Confirmation } from './SecureConfirmationBridge.ts';

// What a model or the service says when a question needs something that only the internet knows.
export const NO_LIVE_DATA = /real[- ]time|live (data|information|weather|updates)|(can(no|')t|unable to) (browse|access the internet)|(don't|do not) have (access|the ability to access)|needs the internet|turn on internet lookups/i;
const OPEN_ACTIONS = ['awaiting_approval', 'approved', 'executing', 'verifying'];

/** Copies, and says so on the button that was pressed. */
export function CopyButton({ text, label }: { text: string; label: string }) {
  const [done, setDone] = useState('');
  useEffect(() => {
    if (!done) return;
    const timer = window.setTimeout(() => setDone(''), 2000);
    return () => clearTimeout(timer);
  }, [done]);
  return (
    <button type="button" onClick={() => navigator.clipboard.writeText(text).then(() => setDone('Copied'), () => setDone('Could not copy'))} aria-label={label} data-tip={done || label}>
      <CopyIcon />{done && <span role="status">{done}</span>}
    </button>
  );
}

/** Turning the lookup on is a privacy choice: what it does is on screen, and it can be for this question only. */
function LookupOffer({ label, onLookup }: { label: string; onLookup: (always: boolean) => void }) {
  const [asking, setAsking] = useState(false);
  if (!asking) return <div className="fix"><button onClick={() => setAsking(true)}>{label}</button></div>;
  return (
    <div className="fix consent" role="group" aria-label="Internet lookup">
      <p>The words of your question will be sent to search engines and weather services. Your documents and mail are not sent.</p>
      <div className="pair">
        <button onClick={() => onLookup(false)}>Just this once</button>
        <button onClick={() => onLookup(true)}>Always allow</button>
        <button onClick={() => setAsking(false)}>Cancel</button>
      </div>
    </div>
  );
}

export function ConversationWorkspace({ turns, actions, proposals, confirmation, busy, onEvidence, onRetry, onEdit, onLookup }: { busy: boolean; onRetry: (question: string) => void; onEdit: (question: string) => void; onLookup?: (question: string, always: boolean) => void; turns: Turn[]; actions: ActionView[]; proposals: Proposal[]; confirmation: Confirmation; onEvidence: (taskId: string, chunkId: string, chunks: string[]) => void }) {
  const last = turns.at(-1);
  // Words fade in only for an answer that arrives now, never for history being shown again.
  const before = useRef<string[]>([]), pending = useRef(new Set<string>()), arrived = useRef(new Set<string>());
  const ids = before.current;
  for (const t of turns) if (!t.done) pending.current.add(t.requestId); else if (pending.current.has(t.requestId)) arrived.current.add(t.requestId);
  if (last?.done && ids.length > 0 && turns.length === ids.length + 1 && ids.every((id, i) => turns[i].requestId === id)) arrived.current.add(last.requestId);
  useEffect(() => { before.current = turns.map(t => t.requestId); }, [turns]);
  // A card sits under the message that asked for it; what waits only for a confirmation is said once, on that card.
  const placed = new Map<string, Proposal[]>();
  const loose: Proposal[] = [];
  for (const p of proposals) {
    const turn = [...turns].reverse().find(t => t.done && t.answer.trim().startsWith(p.asks.trim()));
    if (turn) placed.set(turn.requestId, [...(placed.get(turn.requestId) ?? []), p]); else loose.push(p);
  }
  const open = actions.filter(a => OPEN_ACTIONS.includes(a.state)), finished = actions.filter(a => !OPEN_ACTIONS.includes(a.state));
  // One announcement for a new answer, rather than every message being a live region.
  const announced = last?.done && arrived.current.has(last.requestId) ? last.answer || statusLabel(last) : '';
  return (
    <>
      <h2 className="sr-only">Conversation</h2>
      {!turns.length && !proposals.length && !actions.length && <p className="empty item">Nothing has been asked in this conversation yet.</p>}
      {turns.map(t => {
        const cards = placed.get(t.requestId) ?? [];
        const onCard = t.status === 'needs_clarification' && cards.length > 0;
        return (
          <article className="turn" key={t.requestId}>
            <h3 className="sr-only">You asked</h3>
            <p className="said" title={t.at ? friendlyWhen(t.at) : undefined}>{t.question}</p>
            <div className="acts mine">
              <CopyButton text={t.question} label="Copy your question" />
              <button type="button" onClick={() => onEdit(t.question)} aria-label="Edit and ask again" data-tip="Edit and ask again"><EditIcon /></button>
              {t.at ? <time>{friendlyWhen(t.at)}</time> : null}
            </div>
            <h3 className="sr-only">Kivon answered</h3>
            {!t.done && (
              <ul className="stages">
                {t.stages.map((s, i) => <li key={i} className={i === t.stages.length - 1 ? 'now' : ''}>{i === t.stages.length - 1 ? <Dots order={s.includes('internet') ? 'diagonal' : 'ring'} /> : '✓'} {s}</li>)}
                {!t.stages.length && <li className="now"><Dots order="ring" /> Working</li>}
                {t.at ? <li><Elapsed since={t.at} /></li> : null}
              </ul>
            )}
            {!t.done && t.draft && (
              <div className="drafting">
                <Answer text={t.draft} arriving={false} />
                <div className="status">Still being written. This may change.</div>
              </div>
            )}
            {t.answer && !onCard && <Answer text={t.answer} arriving={arrived.current.has(t.requestId)} failed={t.outcome === 'infrastructure_failure'} />}
            {cards.map(p => <ProposalCard key={p.id} proposal={p} confirmation={confirmation} />)}
            {t.grounding === 'web' && t.done && (
              <div className="status">Looked up on the internet.{t.citations.map(c => {
                const address = /https?:\/\/\S+/.exec(c.source_display_name)?.[0];
                return <div key={c.label} className="passage source">{c.label} {c.source_display_name}{address && <CopyButton text={address} label="Copy address" />}</div>;
              })}</div>
            )}
            {t.grounding !== 'web' && t.citations.length > 0 && (
              <div>{citationNames(t.citations).map((name, i) => (
                <button key={i} className="citation" disabled={!t.taskId} title={t.taskId ? 'Open the cited passage' : 'The passage can no longer be opened'}
                  onClick={() => t.taskId && onEvidence(t.taskId, t.citations[i].chunk_id, t.citations.map(c => c.chunk_id))}><b>{i + 1}</b>{name}</button>
              ))}</div>
            )}
            {citationNotes(t.citations).map(note => <div className="status" key={note}>{note}</div>)}
            {t.done && t.grounding === 'model' && t.status === 'answered' && <div className="status">General answer · not checked against your documents</div>}
            {t === last && t.done && onLookup && !busy && (t.lookupOff || ((t.grounding === 'model' || !t.grounding) && NO_LIVE_DATA.test(t.answer))) && (
              <LookupOffer label={t.lookupOff ? 'Turn on internet lookup and ask again' : 'Look it up on the internet…'} onLookup={always => onLookup(t.question, always)} />
            )}
            {t === last && t.done && (t.status === 'failed' || t.outcome === 'infrastructure_failure') && <div className="fix"><button onClick={() => onRetry(t.question)} disabled={busy}>Try again</button></div>}
            {statusLabel(t) !== '' && !onCard && !t.lookupOff && <div className={`status outcome-${t.outcome ?? 'none'}`} data-outcome={t.outcome ?? ''}>{statusLabel(t)}</div>}
            {t.details.length > 0 && <ul className="small">{t.details.map(line => <li key={line}>{line}</li>)}</ul>}
            {t.done && t.answer && !onCard && (
              <div className="acts">
                <CopyButton text={t.answer} label="Copy the answer" />
                {t === last && <button type="button" onClick={() => onRetry(t.question)} disabled={busy} aria-label="Ask again" data-tip="Ask again"><RetryIcon /></button>}
              </div>
            )}
          </article>
        );
      })}
      {open.map(a => <ActionPreview key={a.id} action={a} confirmation={confirmation} />)}
      {loose.map(p => <ProposalCard key={p.id} proposal={p} confirmation={confirmation} />)}
      {finished.length > 0 && <details className="finished"><summary>{finished.length === 1 ? '1 finished action' : `${finished.length} finished actions`}</summary>{finished.map(a => <ActionPreview key={a.id} action={a} confirmation={confirmation} />)}</details>}
      <p className="sr-only" aria-live="polite">{announced}</p>
    </>
  );
}
