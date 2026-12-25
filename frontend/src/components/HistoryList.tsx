import { useState } from 'react';
import type { ConversationInfo, Conversations } from '../ipc/contract.ts';
import { dayGroup, friendlyWhen } from '../state/when.ts';
import { TrashIcon } from './icons.tsx';

const name = (c: ConversationInfo) => c.title || 'New conversation';

/** Earlier conversations, newest day first. `hidden` are those deleted and still able to be brought back. */
export function HistoryList({ history, hidden, busy, onSelect, onDelete }: { history: Conversations | null; hidden: string[]; busy: boolean; onSelect: (id: string) => void; onDelete: (id: string, title: string) => void }) {
  const [search, setSearch] = useState('');
  if (!history) return <p>Loading…</p>;
  const listed = history.conversations.filter(c => !hidden.includes(c.id) && name(c).toLowerCase().includes(search.trim().toLowerCase()))
    .sort((a, b) => (b.updated_ms ?? 0) - (a.updated_ms ?? 0));
  const dated = listed.some(c => c.updated_ms);
  let last = '';
  return (
    <>
      <input className="search" type="search" autoFocus value={search} onChange={e => setSearch(e.target.value)} placeholder="Search conversation titles" aria-label="Search conversation titles" />
      {busy && <p className="small">Finish or stop the current answer to open or delete a conversation.</p>}
      {listed.map(c => {
        const group = dated ? dayGroup(c.updated_ms) : '';
        const head = group !== last ? group : '';
        last = group;
        return (
          <div key={c.id}>
            {head && <div className="section-title group">{head}</div>}
            <div className="past">
              <button className="historyrow" onClick={() => onSelect(c.id)} disabled={busy}>
                <strong>{name(c)}</strong>
                <small>{c.turns} {c.turns === 1 ? 'question' : 'questions'}{c.updated_ms ? ` · ${friendlyWhen(c.updated_ms)}` : ''}{c.id === history.current ? ' · current' : ''}</small>
              </button>
              <button onClick={() => onDelete(c.id, name(c))} disabled={busy} aria-label={`Delete ${name(c)}`} data-tip="Delete"><TrashIcon /></button>
            </div>
          </div>
        );
      })}
      {!listed.length && <p className="empty">{search ? `Nothing matches “${search}”.` : 'No conversations yet.'}</p>}
    </>
  );
}
