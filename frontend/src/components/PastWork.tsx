// Earlier chats: a list by day, and beside it what the chosen one asked, how each was answered and the files it used.
import { useEffect, useState } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { ConversationInfo, Conversations } from '../ipc/contract.ts';
import { stampFor } from '../state/desk.ts';
import { shownTurn, type Turn } from '../state/store.ts';
import { dayGroup, friendlyWhen, shortWhen } from '../state/when.ts';
import { StampMark } from './ConversationWorkspace.tsx';
import { FileIcon, SearchIcon, TrashIcon } from './icons.tsx';

export const chatName = (c: ConversationInfo) => c.title || 'New chat';
export const questions = (n: number) => `${n} ${n === 1 ? 'question' : 'questions'}`;
const PAGE = 100;
// Below this width there is no room for the preview: a row opens its chat.
const NARROW = '(max-width: 900px)';

/** A file is one the chat used only where it was part of an answer, not a passage shown beside a refusal. */
export const filesUsed = (turns: Turn[]) => [...new Set(turns
  .filter(t => t.status === 'answered' && (t.grounding === 'documents' || t.grounding === 'computed'))
  .flatMap(t => t.citations.map(c => c.source_display_name)))];

interface Props { history: Conversations | null; hidden: string[]; busy: boolean; onSelect: (id: string) => void; onDelete: (id: string, title: string) => void; onAsk: () => void }

/** `hidden` are those deleted and still able to be brought back. */
export function PastWork({ history, hidden, busy, onSelect, onDelete, onAsk }: Props) {
  const [search, setSearch] = useState('');
  const [most, setMost] = useState(PAGE);
  const [chosen, setChosen] = useState('');
  const [narrow, setNarrow] = useState(() => matchMedia(NARROW).matches);
  useEffect(() => {
    const query = matchMedia(NARROW);
    const changed = () => setNarrow(query.matches);
    query.addEventListener('change', changed);
    return () => query.removeEventListener('change', changed);
  }, []);
  // A chat nothing was asked in has nothing to come back to.
  const all = (history?.conversations ?? []).filter(c => c.turns > 0 && !hidden.includes(c.id));
  const needle = search.trim();
  // The service looks in the titles and in what was said, and says which chats hold the words.
  const [held, setHeld] = useState<{ words: string; ids: string[] } | null>(null);
  const [searchProblem, setSearchProblem] = useState('');
  useEffect(() => {
    if (!needle) return;
    let live = true;
    const timer = window.setTimeout(() => bridge.conversations(needle).then(
      c => { if (live) { setHeld({ words: needle, ids: c.conversations.map(x => x.id) }); setSearchProblem(''); } },
      e => live && setSearchProblem(String(e))), 200);
    return () => { live = false; clearTimeout(timer); };
  }, [needle, history]);
  const searching = !!needle && held?.words !== needle && !searchProblem;
  const listed = all.filter(c => !needle || (held?.words === needle && held.ids.includes(c.id))).sort((a, b) => (b.updated_ms ?? 0) - (a.updated_ms ?? 0));
  const current = listed.find(c => c.id === chosen) ?? listed[0];
  if (!history) return <p role="status">Loading…</p>;
  if (!all.length) {
    return (
      <div className="blank">
        <h3>No past chats yet</h3>
        <p>Each chat is kept here with its questions and the files it used.</p>
        <button type="button" className="fill" onClick={onAsk}>Ask your first question</button>
      </div>
    );
  }
  const dated = listed.some(c => c.updated_ms);
  let last = '';
  return (
    <div className="pastwork">
      <div className="pw-list">
        <label className="findbox"><SearchIcon /><input type="search" autoFocus value={search} onChange={e => { setSearch(e.target.value); setMost(PAGE); }} placeholder="Search your chats" aria-label="Search your chats: titles and what was said" /></label>
        <p className="pw-count" role="status">{searching ? 'Searching…' : needle ? `${listed.length} of ${all.length} chats mention “${needle}”` : `${all.length} ${all.length === 1 ? 'chat' : 'chats'}`}</p>
        {busy && <p className="small">Finish or stop the current answer to open or delete a chat.</p>}
        <div className="pw-rows">
          {listed.slice(0, most).map(c => {
            const group = dated ? dayGroup(c.updated_ms) : '';
            const head = group !== last ? group : '';
            last = group;
            const on = !narrow && c.id === current?.id;
            return (
              <div key={c.id}>
                {head && <h3 className="day">{head}</h3>}
                <div className={`chatrow${on ? ' on' : ''}`}>
                  <button type="button" className="open" aria-current={on ? 'true' : undefined} disabled={narrow && busy}
                    onClick={() => (narrow ? onSelect(c.id) : setChosen(c.id))} onDoubleClick={() => { if (!busy) onSelect(c.id); }}>
                    <span className="t">{chatName(c)}</span>
                    <span className="m">{questions(c.turns)}</span>
                    <span className="m when">{shortWhen(c.updated_ms)}</span>
                  </button>
                  <button type="button" className="del" onClick={() => onDelete(c.id, chatName(c))} disabled={busy} aria-label={`Delete ${chatName(c)}`} data-tip="Delete"><TrashIcon /></button>
                </div>
              </div>
            );
          })}
          {searchProblem && <p role="alert">{searchProblem}</p>}
          {!listed.length && !searching && !searchProblem && <p className="blank-line">No chat mentions “{needle}”.</p>}
          {listed.length > most && <button type="button" className="more" onClick={() => setMost(m => m + PAGE)}>Show more ({listed.length - most} left)</button>}
        </div>
      </div>
      {!narrow && current && <Preview key={current.id} chat={current} busy={busy} onOpen={() => onSelect(current.id)} />}
    </div>
  );
}

function Preview({ chat, busy, onOpen }: { chat: ConversationInfo; busy: boolean; onOpen: () => void }) {
  const [turns, setTurns] = useState<Turn[] | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let live = true;
    // Read, not opened: looking at a chat here does not change which one a spoken question goes into.
    bridge.readConversation(chat.id).then(c => live && setTurns(c.turns.map(shownTurn)), e => live && setError(String(e)));
    return () => { live = false; };
  }, [chat.id, chat.updated_ms]);
  const files = filesUsed(turns ?? []);
  return (
    <aside className="pw-preview" aria-label={`Preview of ${chatName(chat)}`}>
      <h3>{chatName(chat)}</h3>
      <p className="small">{[friendlyWhen(chat.updated_ms), questions(chat.turns)].filter(Boolean).join(' · ')}</p>
      <button type="button" className="fill" onClick={onOpen} disabled={busy}>Open this chat</button>
      {error && <p role="alert">{error}</p>}
      {!turns && !error && <p className="small" role="status">Reading…</p>}
      {turns && <ol className="pw-questions">{turns.map(t => {
        const stamp = stampFor(t);
        return <li key={t.requestId}><p>{t.question}</p>{stamp && <StampMark stamp={stamp} />}</li>;
      })}</ol>}
      {files.length > 0 && <>
        <h4>Files it used</h4>
        <ul className="pw-files">{files.map(f => <li key={f}><FileIcon />{f}</li>)}</ul>
      </>}
    </aside>
  );
}
