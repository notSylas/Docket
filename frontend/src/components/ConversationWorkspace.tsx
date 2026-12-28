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
import { BackIcon, CopyIcon, EditIcon, ForwardIcon, RetryIcon, StampIcon, StopIcon } from './icons.tsx';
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

// Gold is kept for what was found in a file.
const found = (s: Stamp) => (s.text.startsWith('Found in your') ? ' found' : '');
export const StampMark = ({ stamp }: { stamp: Stamp }) => <p className={`stamp ${stamp.tone}${found(stamp)}`}><StampIcon tone={stamp.tone} />{stamp.text}</p>;

function Working({ turn, onStop }: { turn: Turn; onStop: () => void }) {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    const timer = window.setTimeout(() => setSlow(true), Math.max(0, SLOW_MS - (Date.now() - (turn.at ?? Date.now()))));
    return () => clearTimeout(timer);
  }, [turn.requestId]);
  return (
    <>
      {slow && <h2 className="headline">This is taking a while.</h2>}
      <p className="working-now" role="status"><StampIcon tone="wait" />{turn.stages.at(-1) ?? 'Working'}{turn.at ? <Elapsed since={turn.at} /> : null}</p>
      {turn.draft && (
        <div className="drafting">
          <Answer text={turn.draft} arriving={false} />
          <p className="status">Still being written. This may change.</p>
        </div>
      )}
      {slow && <p className="under">Still working after 30 seconds. You can stop it and ask about fewer files.</p>}
      <div className="next"><button type="button" onClick={onStop}><StopIcon />Stop</button><span className="small">or press <kbd>Esc</kbd></span></div>
    </>
  );
}

interface Props {
  turn: Turn | null; latest: boolean; actions: ActionView[]; proposals: Proposal[]; confirmation: Confirmation; busy: boolean;
  onRetry: (question: string, mail?: boolean) => void; onEdit: (question: string, mail?: boolean) => void; onReply: () => void; onStop: () => void; onLibrary: () => void;
  onLookup?: (question: string, always: boolean) => void; onEvidence: (taskId: string, chunkId: string, chunks: string[]) => void;
  /** Ask the same question again with no documents chosen. */
  onSearchAll: (question: string) => void;
}

// Questions seen to propose an action, so that one since approved or discarded is not shown as a question back.
const proposed = new Set<string>();

export function Desk({ turn, latest, actions, proposals, confirmation, busy, onRetry, onEdit, onReply, onStop, onLibrary, onLookup, onEvidence, onSearchAll }: Props) {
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
  // The turn that asked for an action is stored as a question back; once that is settled, it asks nothing more.
  if (turn && (asked.length > 0 || own.length > 0)) proposed.add(turn.requestId);
  const settled = !!turn && turn.status === 'needs_clarification' && asked.length === 0 && !waiting && (!!turn.settled || proposed.has(turn.requestId));
  const trouble = turn && !waiting && !settled ? troubleFor(turn) : null;
  const unsettled = own.find(a => a.state === 'failed' || a.state === 'unknown_outcome');
  const stamp: Stamp | null = waiting ? { tone: 'caution', text: 'Waiting for your approval' }
    : unsettled ? { tone: 'bad', text: unsettled.state === 'failed' ? 'Action failed' : 'Not confirmed' }
      : turn && !settled ? stampFor(turn) : null;
  const cited = turn?.done && turn.citations.length > 0 ? turn : null;
  const unverified = !!turn && isUnverified(turn);
  const conflict = !!turn?.violations?.includes('source_conflict');
  const answered = turn?.status === 'answered';
  // Only an answer may be tied to words in a source: not a refusal, a question back or an unverified calculation.
  const mark = !!cited && answered && !unverified && (turn.outcome !== 'insufficient_evidence');
  const pick = cited ? (picked?.turn === cited.requestId ? picked.i : firstProof(cited)) : 0;
  // What waits for approval sits directly under its question; beside a passage it keeps to that column.
  const aside = !!cited;
  const notFound = !!turn && trouble?.title === 'Not found in your documents' && !turn.mail;
  // A search limited to chosen files that found too little can be widened, whether or not anything came back.
  const unfound = !!trouble && !turn!.mail && (notFound || trouble.title === 'Not enough evidence to answer');
  const limited = unfound && (turn!.only?.length ?? 0) > 0;
  const working = !!turn && !turn.done && open === 0;
  const on = `${turn?.requestId}:${pick}`;
  const quote = found.on === on ? found.quote : '';
  const size = !turn?.answer ? '' : turn.answer.length > 420 || /(^|\n)\s*(\||[-*] |\d+\. |```)/.test(turn.answer) ? 'long' : turn.answer.length > 140 ? 'medium' : 'short';
  const step: Record<Step, ReactNode> = {
    retry: <button key="retry" onClick={() => onRetry(turn!.question, turn!.mail)} disabled={busy}>Try again</button>,
    edit: <button key="edit" onClick={() => onEdit(turn!.question, turn!.mail)}>Ask it differently</button>,
    reply: <button key="reply" onClick={onReply}>Reply</button>,
    library: <button key="library" className="link" onClick={onLibrary}>Add a document</button>,
  };
  const short = turn ? findings(turn) : null;
  // A calculation the service worded itself is laid out as a table; anything else is shown as written.
  const parts = turn?.done && !unverified && !trouble && turn.answer ? calculation(turn.answer, turn.grounding) : null;
  const cards = (
    <>
      {own.map(a => <ActionPreview key={a.id} action={a} confirmation={confirmation} onAskAgain={turn && !busy ? () => onRetry(turn.question, turn.mail) : undefined} />)}
      {asked.map(p => <ProposalCard key={p.id} proposal={p} confirmation={confirmation} />)}
    </>
  );
  const waitingBefore = earlier.length + others.length > 0 && (
    <>
      <h2 className="proof-label">Still waiting from earlier</h2>
      {earlier.map(a => <ActionPreview key={a.id} action={a} confirmation={confirmation} />)}
      {others.map(p => <ProposalCard key={p.id} proposal={p} confirmation={confirmation} />)}
    </>
  );
  const announce = turn && arrived ? [trouble?.title, stamp?.text, turn.answer || statusLabel(turn)].filter(Boolean).join('. ') : '';

  return (
    <div className={`desk${aside || working || notFound ? ' has-proof' : ' alone'}`} ref={desk}>
      <h2 className="sr-only">Conversation</h2>
      <section className="said-col" aria-label="Question and answer">
        {turn && (
          <article className="turn" key={turn.requestId}>
            <h3 className="sr-only">You asked</h3>
            <p className="said" title={turn.at ? friendlyWhen(turn.at) : undefined}>{turn.question}</p>
            <h3 className="sr-only">Kivon answered</h3>
            {!turn.done && <Working turn={turn} onStop={onStop} />}
            {/* How it is known comes before what is said. */}
            {/* An action's own card already says it is waiting. */}
            {stamp && !waiting && <StampMark stamp={stamp} />}
            {settled && <p className="under">This request is no longer waiting.</p>}
            {trouble && <>{trouble.title !== stamp?.text && <h2 className={`headline ${stamp?.tone ?? ''}`}>{trouble.title}</h2>}<p className="under">{trouble.didNot}</p></>}
            {short && <dl className="findings"><div><dt>Found</dt><dd>{short.found}</dd></div><div><dt>Not found</dt><dd>{short.missing}</dd></div></dl>}
            {(notFound || limited) && <p className="under">{limited ? `Searched only ${turn.only!.length === 1 ? turn.only![0] : `the ${turn.only!.length} documents you chose`}.` : turn.only ? 'Searched your documents.' : ''}</p>}
            {turn.answer && !onCard && !settled && !notFound && (
              <div className={`said-answer ${trouble ? 'under' : size}`}>
                {unverified ? <Unverified text={turn.answer} arriving={arrived} files={turn.citations.map(c => c.source_display_name)} shown={turn.citations[pick]?.source_display_name ?? ''} onShow={file => setPicked({ turn: turn.requestId, i: turn.citations.findIndex(c => c.source_display_name === file) })} />
                  : parts ? <Calculation parts={parts} />
                    : <Answer text={turn.answer} arriving={arrived} failed={turn.outcome === 'infrastructure_failure'} quote={mark ? quote : ''} />}
              </div>
            )}
            {!onCard && !settled && !turn.lookupOff && !trouble && !unverified && statusLabel(turn) !== '' && <p className="status" data-outcome={turn.outcome ?? ''}>{statusLabel(turn)}</p>}
            {turn.details.length > 0 && <ul className="details">{turn.details.map(line => <li key={line}>{line}</li>)}</ul>}
            {citationNotes(turn.citations).map(note => <p className="status" key={note}>{note}</p>)}
            {trouble && (
              <div className="next">
                {limited && <button type="button" onClick={() => onSearchAll(turn.question)} disabled={busy}>Search all documents</button>}
                {(notFound ? [...trouble.steps].sort((a, b) => Number(a === 'library') - Number(b === 'library')) : trouble.steps).map(s => step[s])}
              </div>
            )}
            {cards}
            {latest && turn.done && onLookup && !busy && (turn.lookupOff || ((turn.grounding === 'model' || !turn.grounding) && NO_LIVE_DATA.test(turn.answer))) && (
              <LookupOffer label={turn.lookupOff ? 'Turn on internet lookup and ask again' : 'Look it up on the internet…'} onLookup={always => onLookup(turn.question, always)} />
            )}
            <div className="acts">
              {turn.done && turn.answer && !onCard && !settled && <CopyButton text={turn.answer} label="Copy the answer">Copy</CopyButton>}
              {latest && turn.done && !unsettled && !waiting && !trouble?.steps.includes('retry') && <button type="button" onClick={() => onRetry(turn.question, turn.mail)} disabled={busy}><RetryIcon />Ask again</button>}
              <button type="button" onClick={() => onEdit(turn.question, turn.mail)}><EditIcon />Edit question</button>
            </div>
          </article>
        )}
        {!aside && waitingBefore}
        {finished.length > 0 && <details className="finished"><summary>{finished.length === 1 ? '1 finished action' : `${finished.length} finished actions`}</summary>{finished.map(a => <ActionPreview key={a.id} action={a} confirmation={confirmation} />)}</details>}
      </section>
      {!aside && working && <aside className="proof-col" aria-hidden="true"><div className="empty-page"><div><p>The page appears here<br />once the answer is checked.</p><i /><i /></div></div></aside>}
      {!aside && notFound && <aside className="proof-col" aria-label="Proof"><div className="empty-page"><p>No page to show.<br />Nothing that was searched answers this.</p></div></aside>}
      {aside && (
        <aside className="proof-col" aria-label="Proof">
          {cited && (
            <Proof turn={cited} pick={pick} onPick={i => setPicked({ turn: cited.requestId, i })} stack={conflict && cited.citations.length < 4} mark={mark} onEvidence={onEvidence} onFound={q => setFound({ on, quote: q })}
              label={conflict ? 'The sources that disagree' : unverified ? 'Sources to check it against' : !answered ? 'Closest passages. They do not answer it' : cited.grounding === 'web' ? 'From the web page' : 'Source'} />
          )}
          {waitingBefore}
        </aside>
      )}
      <Thread desk={desk} />
      <p className="sr-only" aria-live="polite">{announce}</p>
    </div>
  );
}

/** One question is on the desk at a time: these step through the conversation's others. */
export function QuestionSteps({ turns, current, onPick }: { turns: Turn[]; current: string; onPick: (requestId: string) => void }) {
  if (turns.length < 2) return null;
  const at = Math.max(0, turns.findIndex(t => t.requestId === current));
  return (
    <nav className="qnav" aria-label="Questions in this conversation">
      <button type="button" aria-label="Previous question" data-tip={turns[at - 1]?.question} disabled={at === 0} onClick={() => onPick(turns[at - 1].requestId)}><BackIcon /></button>
      <span aria-live="polite">Question {at + 1} of {turns.length}</span>
      <button type="button" aria-label="Next question" data-tip={turns[at + 1]?.question} disabled={at === turns.length - 1} onClick={() => onPick(turns[at + 1].requestId)}><ForwardIcon /></button>
    </nav>
  );
}
