// Accounts Kivon can read. Gmail is the only one. The sign-in itself happens in the person's browser.
import { useCallback, useEffect, useRef, useState } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { MailStatus } from '../ipc/contract.ts';
import { GMAIL_LABEL, gmailState } from '../state/connections.ts';
import { MailIcon } from './icons.tsx';

const POLL_MS = 1500;

export function ConnectionsPanel({ ready }: { ready: boolean }) {
  const [status, setStatus] = useState<MailStatus | null>(null);
  const [unread, setUnread] = useState('');
  const [problem, setProblem] = useState('');
  const [busy, setBusy] = useState(false);
  const [sure, setSure] = useState(false);
  const live = useRef(true);
  const load = useCallback(() => bridge.mail().then(
    s => { if (live.current) { setStatus(s); setUnread(''); } },
    e => { if (live.current) setUnread(String(e)); },
  ), []);
  useEffect(() => { live.current = true; return () => { live.current = false; }; }, []);
  useEffect(() => { if (ready) void load(); }, [ready, load]);

  const state = gmailState(status, unread);
  const g = status?.gmail_connection;
  useEffect(() => {
    if (state !== 'connecting') return;
    const timer = window.setInterval(() => void load(), POLL_MS);
    return () => clearInterval(timer);
  }, [state, load]);

  const run = async (work: () => Promise<unknown>) => {
    setBusy(true);
    setProblem('');
    try { await work(); } catch (e) { setProblem(String(e)); }
    await load();
    if (live.current) { setBusy(false); setSure(false); }
  };
  const connect = () => run(() => bridge.connectGmail());
  const disconnect = () => run(async () => setStatus(await bridge.disconnectGmail()));

  return (
    <>
      <p className="intro">Accounts Kivon can read when you ask about them. Each one is off until you connect it, and you can disconnect it here.</p>
      <article className="connector" aria-labelledby="gmail-name">
        <header>
          <span className="connector-mark" aria-hidden="true"><MailIcon /></span>
          <div><h3 id="gmail-name">Gmail</h3><p>Ask about your mail. Read only.</p></div>
          <span className={`state-tag ${state}`} role="status">{GMAIL_LABEL[state]}</span>
        </header>

        {state === 'unavailable' && <>
          <p role="alert">{unread || 'This version of the Kivon service cannot report a Gmail connection.'}</p>
          <div className="buttons"><button onClick={() => void load()}>Check again</button></div>
        </>}

        {state === 'not_set_up' && <p>This copy of Kivon has no Google app set up, so Gmail cannot be connected. Whoever installed it has to add one first.</p>}

        {state === 'not_connected' && <>
          <p>Connecting opens Google’s sign-in page in your browser. Google asks you to allow read-only access.</p>
          <div className="buttons"><button className="primary" onClick={connect} disabled={busy}>Connect Gmail</button></div>
        </>}

        {state === 'connecting' && <>
          <p>Finish signing in in your browser. This page updates by itself.</p>
          <div className="buttons"><button onClick={disconnect} disabled={busy}>Cancel sign-in</button></div>
        </>}

        {state === 'error' && <>
          <p role="alert" className="trouble">{g!.error}</p>
          <div className="buttons"><button className="primary" onClick={connect} disabled={busy}>Try again</button></div>
        </>}

        {state === 'connected' && <>
          <dl className="facts">
            <div><dt>Account</dt><dd>{g!.account ?? 'Address not reported'}</dd></div>
            <div><dt>Access</dt><dd>Read only</dd></div>
            <div><dt>Sign-in</dt><dd>{g!.remembered ? 'Remembered on this computer' : 'Kept until Kivon closes'}</dd></div>
          </dl>
          {g!.error && <p role="alert" className="trouble">{g!.error}</p>}
          {sure
            ? <div className="confirm" role="group" aria-label="Confirm disconnect">
              <p>Disconnect {g!.account ?? 'this account'}? Answers drawn from its mail are erased.</p>
              <div className="buttons"><button className="danger" onClick={disconnect} disabled={busy}>{busy ? 'Disconnecting…' : 'Disconnect'}</button><button autoFocus onClick={() => setSure(false)} disabled={busy}>Keep connected</button></div>
            </div>
            : <div className="buttons"><button onClick={() => setSure(true)}>Disconnect…</button></div>}
        </>}

        {problem && <p role="alert" className="trouble">{problem}</p>}

        <div className="scope-list">
          <div><h4>What is read</h4><ul><li>Sender, date, subject and text of messages a question needs</li><li>Names of attachments</li></ul></div>
          <div><h4>What is not</h4><ul><li>Attachment files are not downloaded</li><li>Nothing is sent, drafted, changed or deleted</li></ul></div>
        </div>
      </article>
    </>
  );
}
