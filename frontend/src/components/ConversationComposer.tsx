import { forwardRef, useEffect, useState } from 'react';
import { Plus, SendIcon } from './icons.tsx';

/** Words put into the box from outside; `n` tells one putting from the next. */
export interface Draft { text: string; add: boolean; n: number }

export const ConversationComposer = forwardRef<HTMLInputElement, { disabled: boolean; onSend: (text: string) => void; onLibrary: () => void; draft: Draft }>(
  function Composer({ disabled, onSend, onLibrary, draft }, ref) {
    const [text, setText] = useState('');
    // A typed letter joins what is there; a suggestion fills only an empty box.
    useEffect(() => { if (draft.n) setText(t => (draft.add ? t + draft.text : t.trim() ? t : draft.text)); }, [draft]);
    return (
      <form className="composer" onSubmit={e => { e.preventDefault(); const q = text.trim(); if (q && !disabled) { onSend(q); setText(''); } }}>
        <button type="button" onClick={onLibrary} aria-label="Show documents" data-tip="Documents"><Plus /></button>
        <input ref={ref} value={text} onChange={e => setText(e.target.value)} maxLength={4000} autoComplete="off" aria-label="Ask Kivon" placeholder="Ask Kivon anything…" />
        <button className="send" aria-label="Send request" disabled={disabled || !text.trim()}><SendIcon /></button>
      </form>
    );
  });
