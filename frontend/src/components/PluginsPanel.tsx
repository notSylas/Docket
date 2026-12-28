// What Kivon can be connected to. Gmail is the only one there is; a second would be another row here.
import { useState } from 'react';
import { GMAIL_EXAMPLES, GMAIL_LABEL } from '../state/connections.ts';
import { GmailLogo } from './GmailLogo.tsx';
import { BackIcon, ForwardIcon, MoreIcon, Plus } from './icons.tsx';
import { Menu } from './Menu.tsx';
import type { Mail } from './useMail.ts';

const ONE_LINE = 'Read your mail and find what needs attention. Read only.';

interface Props { mail: Mail; open: '' | 'gmail'; onOpen: (plugin: '' | 'gmail') => void; onAsk: (text: string) => void }

export function PluginsPanel({ mail, open, onOpen, onAsk }: Props) {
  const [search, setSearch] = useState('');
  // Set when Disconnect was chosen in the list, so that the confirmation is what is shown.
  const [leaving, setLeaving] = useState(false);
  if (open === 'gmail') return <Gmail mail={mail} leaving={leaving} setLeaving={setLeaving} onBack={() => { setLeaving(false); onOpen(''); }} onAsk={onAsk} />;
  const { state } = mail;
  const found = `gmail ${ONE_LINE}`.toLowerCase().includes(search.trim().toLowerCase());
  const show = (disconnect = false) => { setLeaving(disconnect); onOpen('gmail'); };
  return (
    <>
      <input className="search" type="search" value={search} onChange={e => setSearch(e.target.value)} placeholder="Search plugins" aria-label="Search plugins" />
      <ul className="plugins">
        {found && <li>
          <button className="plugin-open" onClick={() => show()}>
            <GmailLogo size={32} />
            <span><strong>Gmail</strong><small>{ONE_LINE}</small></span>
          </button>
          {state !== 'not_connected' && <span className={`state-tag ${state}`} role="status">{GMAIL_LABEL[state]}</span>}
          {state === 'connected'
            ? <Menu label="Gmail options" className="icon-button" button={<MoreIcon />}>
              <button type="button" onClick={() => show()}>Settings</button>
              <button type="button" onClick={() => show(true)}>Disconnect…</button>
            </Menu>
            : <button className="icon-button" aria-label="Add Gmail" data-tip="Add Gmail" disabled={mail.busy} onClick={() => { show(); if (state === 'not_connected') void mail.connect(); }}><Plus /></button>}
        </li>}
      </ul>
      {!found && <p className="empty">Nothing matches “{search}”.</p>}
    </>
  );
}

function Gmail({ mail, leaving, setLeaving, onBack, onAsk }: { mail: Mail; leaving: boolean; setLeaving: (on: boolean) => void; onBack: () => void; onAsk: (text: string) => void }) {
  const { state, gmail: g, busy, problem, unread } = mail;
  const connected = state === 'connected';
  const disconnect = () => { void mail.disconnect().then(() => setLeaving(false)); };
  return (
    <div className="connector">
      <button className="back" onClick={onBack}><BackIcon />Plugins</button>
      <header>
        <GmailLogo size={48} />
        <div><h3>Gmail</h3><p>Read your Gmail</p></div>
        {state === 'not_connected' && <button className="primary" onClick={mail.connect} disabled={busy}>Connect Gmail</button>}
        {state === 'error' && <button className="primary" onClick={mail.connect} disabled={busy}>Try again</button>}
        {state === 'connecting' && <button onClick={mail.cancel} disabled={busy}>Cancel sign-in</button>}
        {connected && <button className="primary" onClick={() => onAsk('')}>Try in chat</button>}
        {state === 'unavailable' && <button onClick={() => void mail.load()}>Check again</button>}
      </header>

      {state === 'unavailable' && <p role="alert">{unread || 'This version of the Kivon service cannot report a Gmail connection.'}</p>}
      {state === 'not_set_up' && <p>This copy of Kivon has no Google app set up, so Gmail cannot be connected. Whoever installed it has to add one first.</p>}
      {state === 'not_connected' && <p>Connecting opens Google’s sign-in page in your browser. Google asks you to allow read-only access.</p>}
      {state === 'connecting' && <p role="status">Finish signing in in your browser. This page updates by itself.</p>}
      {state === 'restoring' && <p role="status">Restoring your saved sign-in. This page updates by itself.</p>}
      {state === 'error' && <p role="alert" className="trouble">{g!.error}</p>}
      {problem && <p role="alert" className="trouble">{problem}</p>}

      <h4>Ask things like</h4>
      <ul className="examples">
        {GMAIL_EXAMPLES.map(e => {
          const words = e.endsWith(' ') ? `${e}…` : e;
          return <li key={e}>{connected ? <button onClick={() => onAsk(e)}><span>{words}</span><ForwardIcon /></button> : <span>{words}</span>}</li>;
        })}
      </ul>
      {!connected && <p className="hint">These work once Gmail is connected.</p>}

      <p>Kivon looks through your recent mail and the threads that match your words, and answers by quoting the messages. It cannot write, send or organise mail.</p>

      <div className="scope-list">
        <div><h4>What is read</h4><ul><li>Sender, date, subject and text of messages a question needs</li><li>Names of attachments</li></ul></div>
        <div><h4>What is not</h4><ul><li>Attachment files are not downloaded</li><li>Nothing is sent, drafted, changed or deleted</li></ul></div>
      </div>

      <h4>Account</h4>
      <dl className="facts">
        <div><dt>Status</dt><dd><span className={`state-tag ${state}`} role="status">{GMAIL_LABEL[state]}</span></dd></div>
        {connected && <>
          <div><dt>Address</dt><dd>{g!.account ?? 'Address not reported'}</dd></div>
          <div><dt>Access</dt><dd>Read only</dd></div>
          <div><dt>Sign-in</dt><dd>{g!.remembered ? 'Remembered on this computer' : 'Kept until Kivon closes'}</dd></div>
        </>}
      </dl>
      {connected && g!.error && <p role="alert" className="trouble">{g!.error}</p>}
      {/* A saved sign-in that cannot be restored yet can still be removed. */}
      {(connected || (state === 'error' && g!.remembered)) && (leaving
        ? <div className="confirm" role="group" aria-label="Confirm disconnect">
          <p>Disconnect {g!.account ?? 'this account'}? Answers drawn from its mail are erased.</p>
          <div className="buttons"><button className="danger" onClick={disconnect} disabled={busy}>{busy ? 'Disconnecting…' : 'Disconnect'}</button><button autoFocus onClick={() => setLeaving(false)} disabled={busy}>Keep connected</button></div>
        </div>
        : <div className="buttons"><button onClick={() => setLeaving(true)}>Disconnect…</button></div>)}
    </div>
  );
}
