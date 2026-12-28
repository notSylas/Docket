// The desk: one question and its answer on the left, what it was taken from (or what waits for approval) on the right.
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { findings, isUnverified, stampFor, troubleFor, type Stamp, type Step } from '../state/desk.ts';
import { calculation } from '../state/calc.ts';
import { Calculation } from './Calculation.tsx';
import { Unverified } from './Unverified.tsx';
import { citationNotes, statusLabel, type Turn } from '../state/store.ts';
import { friendlyWhen } from '../state/when.ts';
import type { ActionView, Proposal } from '../ipc/contract.ts';
import { ProposalCard } from './ProposalCard.tsx';
import { ActionPreview } from './ActionPreview.tsx';
import { Elapsed } from './Elapsed.tsx';
import { Answer } from './Answer.tsx';
import { firstProof, Proof } from './Proof.tsx';
import { Thread } from './Thread.tsx';
import { CopyIcon, EditIcon, RetryIcon } from './icons.tsx';
import type { Confirmation } from './SecureConfirmationBridge.ts';

// What a model or the service says when a question needs something that only the internet knows.
export const NO_LIVE_DATA = /real[- ]time|live (data|information|weather|updates)|(can(no|')t|unable to) (browse|access the internet)|(don't|do not) have (access|the ability to access)|needs the internet|turn on internet lookups/i;
export const OPEN_ACTIONS = ['awaiting_approval', 'approved', 'executing', 'verifying'];
/** After this long a question is said to be slow, with a way to stop it. */
const SLOW_MS = 30000;

/** Copies, and says so on the button that was pressed. */
export function CopyButton({ text, label, children }: { text: string; label: string; children?: ReactNode }) {
  const [done, setDone] = useState('');
  useEffect(() => {
    if (!done) return;
    const timer = window.setTimeout(() => setDone(''), 2000);
    return () => clearTimeout(timer);
  }, [done]);
  return (
    <button type="button" onClick={() => navigator.clipboard.writeText(text).then(() => setDone('Copied'), () => setDone('Could not copy'))} aria-label={label} data-tip={done || label}>
      <CopyIcon />{done ? <span role="status">{done}</span> : children}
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

const SIGNS: Record<Stamp['tone'], string> = { ok: '✓', plain: 'i', caution: '!', bad: '✕' };
export const StampMark = ({ stamp }: { stamp: Stamp }) => <p className={`stamp ${stamp.tone}`}><span aria-hidden="true">{SIGNS[stamp.tone]}</span>{stamp.text}</p>;

function Working({ turn, onStop }: { turn: Turn; onStop: () => void }) {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    const timer = window.setTimeout(() => setSlow(true), Math.max(0, SLOW_MS - (Date.now() - (turn.at ?? Date.now()))));
    return () => clearTimeout(timer);
  }, [turn.requestId]);
  return (
    <>
      {slow && <h2 className="headline">This is taking a while.</h2>}
      <p className="working-now" role="status"><i aria-hidden="true" />{turn.stages.at(-1) ?? 'Working'}{turn.at ? <Elapsed since={turn.at} /> : null}</p>
      {turn.draft && (
        <div className="drafting">
          <p className="stamp caution"><span aria-hidden="true">!</span>Still being written. This may change.</p>
          <Answer text={turn.draft} arriving={false} />
        </div>
      )}
      {slow && <><p className="under">Still working after 30 seconds. You can stop it and ask about fewer files.</p><div className="next"><button onClick={onStop}>Stop</button></div></>}
    </>
  );
}

interface Props {
  turn: Turn | null; latest: boolean; actions: ActionView[]; proposals: Proposal[]; confirmation: Confirmation; busy: boolean;
  onRetry: (question: string, mail?: boolean) => void; onEdit: (question: string, mail?: boolean) => void; onReply: () => void; onStop: () => void; onLibrary: () => void;
  onLookup?: (question: string, always: boolean) => void; onEvidence: (taskId: string, chunkId: string, chunks: string[]) => void;
}

export function Desk({ turn, latest, actions, proposals, confirmation, busy, onRetry, onEdit, onReply, onStop, onLibrary, onLookup, onEvidence }: Props) {
  const desk = useRef<HTMLDivElement>(null);
  const [picked, setPicked] = useState<{ turn: string; i: number } | null>(null);
  // The words found on the page now shown, kept with the page they were found on.
  const [found, setFound] = useState({ on: '', quote: '' });
  // An answer that arrives now is announced and faded in; one shown again from history is not.
  const pending = useRef(new Set<string>());
  if (turn && !turn.done) pending.current.add(turn.requestId);
  const arrived = !!turn?.done && pending.current.has(turn.requestId);

  // What waits for approval belongs to the question that caused it: a proposal to the message that asked for it, an
  // action to the question it was started by. The newest desk also shows what is still open from before, set apart.
  const since = (a: ActionView) => !!turn?.at && (a.created_ms ?? 0) >= turn.at - 2000;
  const asked = turn?.done ? proposals.filter(p => turn.answer.includes(p.asks.trim())) : [];
  const own = latest ? actions.filter(since) : [];
  const earlier = latest ? actions.filter(a => !since(a) && OPEN_ACTIONS.includes(a.state)) : [];
  const others = latest ? proposals.filter(p => !asked.includes(p)) : [];
  const finished = latest ? actions.filter(a => !since(a) && !OPEN_ACTIONS.includes(a.state)) : [];
  const waiting = asked.length > 0 || own.some(a => a.state === 'awaiting_approval');
  const open = own.length + asked.length + earlier.length + others.length;

  const onCard = turn?.status === 'needs_clarification' && asked.length > 0;
  const trouble = turn && !waiting ? troubleFor(turn) : null;
  const unsettled = own.find(a => a.state === 'failed' || a.state === 'unknown_outcome');
  const stamp: Stamp | null = waiting ? { tone: 'caution', text: 'Waiting for your approval' }
    : unsettled ? { tone: 'bad', text: unsettled.state === 'failed' ? 'Action failed' : 'Not confirmed' }
      : turn ? stampFor(turn) : null;
  const cited = turn?.done && turn.citations.length > 0 ? turn : null;
  const unverified = !!turn && isUnverified(turn);
  const conflict = !!turn?.violations?.includes('source_conflict');
  const answered = turn?.status === 'answered';
  // Only an answer may be tied to words in a source: not a refusal, a question back or an unverified calculation.
  const mark = !!cited && answered && !unverified && (turn.outcome !== 'insufficient_evidence');
  const pick = cited ? (picked?.turn === cited.requestId ? picked.i : firstProof(cited)) : 0;
  const aside = open > 0 || !!cited;
  const on = `${turn?.requestId}:${pick}`;
  const quote = found.on === on ? found.quote : '';
  const size = !turn?.answer ? '' : turn.answer.length > 420 || /(^|\n)\s*(\||[-*] |\d+\. |```)/.test(turn.answer) ? 'long' : turn.answer.length > 140 ? 'medium' : 'short';
  const step: Record<Step, ReactNode> = {
    retry: <button key="retry" onClick={() => onRetry(turn!.question, turn!.mail)} disabled={busy}>Try again</button>,
    edit: <button key="edit" onClick={() => onEdit(turn!.question, turn!.mail)}>Ask it differently</button>,
    reply: <button key="reply" onClick={onReply}>Reply</button>,
    library: <button key="library" onClick={onLibrary}>Add a document</button>,
  };
  const short = turn ? findings(turn) : null;
  // A calculation the service worded itself is laid out as a table; anything else is shown as written.
  const parts = turn?.done && !unverified && !trouble && turn.answer ? calculation(turn.answer, turn.grounding) : null;
  const announce = turn && arrived ? [trouble?.title, stamp?.text, turn.answer || statusLabel(turn)].filter(Boolean).join('. ') : '';

  return (
    <div className={`desk${aside ? ' has-proof' : ''}`} ref={desk}>
      <h2 className="sr-only">Conversation</h2>
      <section className="said-col" aria-label="Question and answer">
        {turn && (
          <article className="turn" key={turn.requestId}>
            <h3 className="sr-only">You asked</h3>
            <p className="said" title={turn.at ? friendlyWhen(turn.at) : undefined}>{turn.question}</p>
            <h3 className="sr-only">Kivon answered</h3>
            {!turn.done && <Working turn={turn} onStop={onStop} />}
            {/* How it is known comes before what is said. */}
            {stamp && <StampMark stamp={stamp} />}
            {trouble && <><h2 className={`headline ${stamp?.tone ?? ''}`}>{trouble.title}</h2><p className="under">{trouble.didNot}</p></>}
            {short && <dl className="findings"><div><dt>Found</dt><dd>{short.found}</dd></div><div><dt>Not found</dt><dd>{short.missing}</dd></div></dl>}
            {turn.answer && !onCard && (
              <div className={`said-answer ${trouble ? 'under' : size}`}>
                {unverified ? <Unverified text={turn.answer} arriving={arrived} />
                  : parts ? <Calculation parts={parts} />
                    : <Answer text={turn.answer} arriving={arrived} failed={turn.outcome === 'infrastructure_failure'} quote={mark ? quote : ''} />}
              </div>
            )}
            {!onCard && !turn.lookupOff && !trouble && !unverified && statusLabel(turn) !== '' && <p className="status" data-outcome={turn.outcome ?? ''}>{statusLabel(turn)}</p>}
            {unverified && <p className="status">Kivon did not check this result. Compare it with the passages before you use it.</p>}
            {turn.details.length > 0 && <ul className="details">{turn.details.map(line => <li key={line}>{line}</li>)}</ul>}
            {citationNotes(turn.citations).map(note => <p className="status" key={note}>{note}</p>)}
            {trouble && <div className="next">{trouble.steps.map(s => step[s])}</div>}
            {latest && turn.done && onLookup && !busy && (turn.lookupOff || ((turn.grounding === 'model' || !turn.grounding) && NO_LIVE_DATA.test(turn.answer))) && (
              <LookupOffer label={turn.lookupOff ? 'Turn on internet lookup and ask again' : 'Look it up on the internet…'} onLookup={always => onLookup(turn.question, always)} />
            )}
            <div className="acts">
              {turn.done && turn.answer && !onCard && <CopyButton text={turn.answer} label="Copy the answer">Copy</CopyButton>}
              {latest && turn.done && !unsettled && !waiting && !trouble?.steps.includes('retry') && <button type="button" onClick={() => onRetry(turn.question, turn.mail)} disabled={busy}><RetryIcon />Ask again</button>}
              <button type="button" onClick={() => onEdit(turn.question, turn.mail)}><EditIcon />Edit question</button>
              <CopyButton text={turn.question} label="Copy your question">Copy question</CopyButton>
              {turn.at ? <time>{friendlyWhen(turn.at)}</time> : null}
            </div>
          </article>
        )}
        {finished.length > 0 && <details className="finished"><summary>{finished.length === 1 ? '1 finished action' : `${finished.length} finished actions`}</summary>{finished.map(a => <ActionPreview key={a.id} action={a} confirmation={confirmation} />)}</details>}
      </section>
      {aside && (
        <aside className="proof-col" aria-label={waiting ? 'Waiting for you' : open ? 'Actions' : 'Proof'}>
          {own.map(a => <ActionPreview key={a.id} action={a} confirmation={confirmation} />)}
          {asked.map(p => <ProposalCard key={p.id} proposal={p} confirmation={confirmation} />)}
          {cited && (
            <Proof turn={cited} pick={pick} onPick={i => setPicked({ turn: cited.requestId, i })} stack={conflict && cited.citations.length < 4} mark={mark} onEvidence={onEvidence} onFound={q => setFound({ on, quote: q })}
              label={conflict ? 'The sources that disagree' : unverified ? 'Sources to check it against' : !answered ? 'Closest passages. They do not answer it' : cited.grounding === 'web' ? 'From the web page' : 'Source'} />
          )}
          {earlier.length + others.length > 0 && <h2 className="proof-label">Still waiting from earlier</h2>}
          {earlier.map(a => <ActionPreview key={a.id} action={a} confirmation={confirmation} />)}
          {others.map(p => <ProposalCard key={p.id} proposal={p} confirmation={confirmation} />)}
        </aside>
      )}
      <Thread desk={desk} />
      <p className="sr-only" aria-live="polite">{announce}</p>
    </div>
  );
}

const SHOWN = 4;
/** The conversation's earlier questions: the newest few, and the rest one press away. */
export function PastQuestions({ turns, current, onPick }: { turns: Turn[]; current: string; onPick: (requestId: string) => void }) {
  const [all, setAll] = useState(false);
  if (turns.length < 2) return null;
  const recent = turns.slice(-SHOWN);
  // The one on the desk is always among those shown.
  const chosen = turns.find(t => t.requestId === current);
  if (chosen && !recent.includes(chosen)) recent[0] = chosen;
  const item = (t: Turn) => (
    <button key={t.requestId} type="button" aria-current={t.requestId === current ? 'true' : undefined} onClick={() => { onPick(t.requestId); setAll(false); }} title={t.question}>
      <span>{t.question}</span>
    </button>
  );
  return (
    <nav className="past-questions" aria-label="Questions in this conversation">
      {all ? <div className="every">{turns.map(item)}</div> : recent.map(item)}
      {turns.length > SHOWN && <button type="button" className="more" aria-expanded={all} onClick={() => setAll(a => !a)}>{all ? 'Show fewer' : `All ${turns.length}`}</button>}
    </nav>
  );
}
