import { forwardRef, useEffect, useImperativeHandle, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { AttachIcon, SendIcon, StopIcon } from './icons.tsx';

/** Words put into the box from outside; `n` tells one putting from the next. A letter typed elsewhere joins what is
 *  there, a suggestion fills only an empty box, and anything else goes on a new line: a draft is never replaced. */
export interface Draft { text: string; how: 'type' | 'suggest' | 'add'; n: number }

export const MAX_TEXT = 4000; // the service takes no more

export const ConversationComposer = forwardRef<HTMLTextAreaElement, { ready: boolean; busy: boolean; onSend: (text: string) => void; onStop: () => void; onLibrary: () => void; draft: Draft; listening: boolean; waves: ReactNode; voice: ReactNode; micSends: boolean; plugins: ReactNode; tag: ReactNode; hint: (text: string) => string; onSent: () => void }>(
  function Composer({ ready, busy, onSend, onStop, onLibrary, draft, listening, waves, voice, micSends, plugins, tag, hint, onSent }, ref) {
    const [text, setText] = useState('');
    const [cut, setCut] = useState(false);
    const box = useRef<HTMLTextAreaElement>(null);
    useImperativeHandle(ref, () => box.current!);
    useEffect(() => {
      if (!draft.n) return;
      setText(t => (draft.how === 'type' ? t + draft.text : !t.trim() ? draft.text : draft.how === 'add' ? `${t}\n${draft.text}` : t).slice(0, MAX_TEXT));
    }, [draft]);
    useLayoutEffect(() => {
      const el = box.current!;
      el.style.height = 'auto';
      el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
    }, [text]);
    const send = () => { const q = text.trim(); if (q && ready && !busy) { onSend(q); setText(''); setCut(false); onSent(); } };
    return (
      <>
        <form className={`composer${waves ? ' waving' : ''}`} onSubmit={e => { e.preventDefault(); send(); }}>
          <button type="button" onClick={onLibrary} aria-label="Documents" data-tip="Add or choose documents"><AttachIcon /></button>
          {plugins}
          {tag}
          <textarea ref={box} rows={1} value={text} maxLength={MAX_TEXT} aria-label="Ask Kivon" placeholder={listening ? 'Listening…' : 'Ask a question'}
            onChange={e => { setText(e.target.value); setCut(false); }}
            onPaste={e => { const el = e.currentTarget; if (e.clipboardData.getData('text').length > MAX_TEXT - (el.value.length - (el.selectionEnd - el.selectionStart))) setCut(true); }}
            onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(); } }} />
          {waves}
          {voice}
          {/* One send button at a time: while what is being said can be sent, the microphone is it. */}
          {busy
            ? <button type="button" className="send" onClick={onStop} aria-label="Stop the answer" data-tip="Stop (Esc)"><StopIcon /></button>
            : !micSends && <button className="send" aria-label="Send" data-tip="Send (Enter)" disabled={!ready || !text.trim()}><SendIcon /></button>}
        </form>
        {(cut || text.length > MAX_TEXT - 500) && <p className="small limit" role="status">{cut ? `Only the first ${MAX_TEXT} characters were kept.` : `${text.length} of ${MAX_TEXT} characters`}</p>}
        {tag && hint(text) !== '' && <p className="small limit" role="status">{hint(text)}</p>}
        {busy && text.trim() !== '' && <p className="small limit" role="status">You can send this when the answer is finished, or stop it first.</p>}
      </>
    );
  });
