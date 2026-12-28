// The empty desk's way back: the last answer, still tied to the sentence it came from, and the chats before it.
import { useEffect, useRef, useState } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { ConversationInfo, Conversations } from '../ipc/contract.ts';
import { isUnverified, locate, stampFor, threadFor, troubleFor } from '../state/desk.ts';
import { shownTurn, type Turn } from '../state/store.ts';
import { shortWhen } from '../state/when.ts';
import { Answer } from './Answer.tsx';
import { StampMark } from './ConversationWorkspace.tsx';
import { ForwardIcon } from './icons.tsx';
import { Folder } from './Folder.tsx';
import { present, tableRows } from './passage.ts';
import { chatName, questions } from './PastWork.tsx';
import { firstProof, Marked } from './Proof.tsx';
import { Thread } from './Thread.tsx';

/** A longer answer is read in its chat, not here. */
const SHORT = 240;

interface Props { history: Conversations | null; hidden: string[]; busy: boolean; onOpen: (id: string) => void; onAll: () => void }

export function Home({ history, hidden, busy, onOpen, onAll }: Props) {
  const chats = (history?.conversations ?? []).filter(c => c.turns > 0 && !hidden.includes(c.id))
    .sort((a, b) => (b.updated_ms ?? 0) - (a.updated_ms ?? 0));
  const [first, ...rest] = chats;
  if (!first) return null;
  return (
    <div className="home">
      <Resume key={first.id} chat={first} busy={busy} onOpen={() => onOpen(first.id)} />
      {rest.length > 0 && (
        <section className="recent" aria-label="Recent chats">
          <div className="sec"><h2>Recent chats</h2><button type="button" className="link" onClick={onAll}>All past work</button></div>
          {rest.slice(0, 3).map(c => (
            <div className="chatrow" key={c.id}>
              <button type="button" className="open" onClick={() => onOpen(c.id)} disabled={busy}>
                <span className="t">{chatName(c)}</span>
                <span className="m">{questions(c.turns)}</span><span className="m when">{shortWhen(c.updated_ms)}</span>
              </button>
            </div>
          ))}
        </section>
      )}
    </div>
  );
}

function Resume({ chat, busy, onOpen }: { chat: ConversationInfo; busy: boolean; onOpen: () => void }) {
  const card = useRef<HTMLDivElement>(null);
  const [turn, setTurn] = useState<Turn | null>(null);
  // The passage as the service reads it now. Without that, none is shown: a stored copy may outlive its file.
  const [passage, setPassage] = useState<{ file: string; text: string } | null>(null);
  useEffect(() => {
    let live = true;
    setPassage(null);
    bridge.readConversation(chat.id).then(async c => {
      const last = c.turns.map(shownTurn).at(-1);
      if (!live || !last) return;
      setTurn(last);
      const cited = last.citations[firstProof(last)];
      if (last.status !== 'answered' || isUnverified(last) || troubleFor(last) || !last.taskId || !cited || (last.grounding !== 'documents' && last.grounding !== 'computed')) return;
      const evidence = await bridge.evidence(last.taskId, cited.chunk_id);
      if (live && evidence.passage) setPassage({ file: cited.source_display_name, text: evidence.passage.text });
    }).catch(() => {});
    return () => { live = false; };
  }, [chat.id, chat.updated_ms]);
  // A stored question back may be a question or an approval since given or refused, so only its own words are shown.
  const asked = turn?.status === 'needs_clarification';
  const stamp = turn && !asked ? stampFor(turn) : null;
  const trouble = turn && !asked ? troubleFor(turn) : null;
  // The sentences the answer's own words were found in, and only those.
  let shown: { text: string; found: NonNullable<ReturnType<typeof locate>> } | null = null;
  if (turn && passage) {
    for (const part of present(passage.text, passage.file)) {
      if (part.heading || tableRows(part.text)) continue;
      const found = locate(turn.answer, turn.question, part.text);
      if (!found) continue;
      const from = found.spans[0].from, to = found.spans[found.spans.length - 1].to;
      shown = { text: part.text.slice(from, to), found: { quote: found.quote, spans: found.spans.map(s => ({ from: s.from - from, to: s.to - from })) } };
      break;
    }
  }
  const short = !!turn && !asked && !trouble && !!turn.answer && turn.answer.length <= SHORT && !isUnverified(turn);
  const quote = turn && short && shown && shown.found.spans.length === 1 ? threadFor(turn, shown.found.quote) : '';
  return (
    <section className="resume" aria-label="Where you left off">
      <h2>Where you left off</h2>
      <div className="resume-card" ref={card}>
        <div className="said-col">
          <p className="said">{turn?.question ?? chatName(chat)}</p>
          {stamp && <StampMark stamp={stamp} />}
          {trouble && <p className="under">{trouble.didNot}</p>}
          {short && <div className="said-answer"><Answer text={turn.answer} arriving={false} quote={quote} /></div>}
          <div className="next"><button type="button" onClick={onOpen} disabled={busy}>Open this chat<ForwardIcon /></button></div>
        </div>
        {passage && (
          <div className="proof-col">
            <div className="ftab"><Folder /><span>{passage.file}</span></div>
            {shown && <article className="paper"><p><Marked text={shown.text} found={shown.found} /></p></article>}
          </div>
        )}
        <Thread desk={card} />
      </div>
    </section>
  );
}
