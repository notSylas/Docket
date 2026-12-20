import { forwardRef, useState } from 'react';
import { Plus, SendIcon } from './icons.tsx';

export const ConversationComposer = forwardRef<HTMLInputElement, { disabled: boolean; onSend: (text: string) => void; onLibrary: () => void }>(
  function Composer({ disabled, onSend, onLibrary }, ref) {
    const [text, setText] = useState('');
    return (
      <form className="composer" onSubmit={e => { e.preventDefault(); const q = text.trim(); if (q && !disabled) { onSend(q); setText(''); } }}>
        <button type="button" onClick={onLibrary} aria-label="Show documents" title="Documents"><Plus /></button>
        <input ref={ref} value={text} onChange={e => setText(e.target.value)} maxLength={4000} autoComplete="off" autoFocus aria-label="Ask Kivon" placeholder="Ask Kivon anything…" />
        <button className="send" aria-label="Send request" disabled={disabled || !text.trim()}><SendIcon /></button>
      </form>
    );
  });
