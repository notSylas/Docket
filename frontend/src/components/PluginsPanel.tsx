// What Kivon can be connected to. Gmail is the only one there is; a second would be another row here.
import { useState } from 'react';
import { GMAIL_EXAMPLES, GMAIL_LABEL } from '../state/connections.ts';
import { GmailLogo } from './GmailLogo.tsx';
import { BackIcon, CheckIcon, CloseIcon, ForwardIcon, StampIcon } from './icons.tsx';
import type { Mail } from './useMail.ts';

const ONE_LINE = 'Ask about your mail. Read only.';

interface Props { mail: Mail; open: '' | 'gmail'; onOpen: (plugin: '' | 'gmail') => void; onAsk: (text: string) => void }

export function PluginsPanel({ mail, open, onOpen, onAsk }: Props) {
  if (open === 'gmail') return <Gmail mail={mail} onBack={() => onOpen('')} onAsk={onAsk} />;
  const { state } = mail;
  return (
    <>
      <ul className="plugins">
        <li>
          <GmailLogo size={44} />
          <div><h3>Gmail</h3><p>{ONE_LINE}</p></div>
          {state !== 'not_connected' && <span className={`state-tag ${state}`} role="status">{GMAIL_LABEL[state]}</span>}
          <button type="button" className="quiet" onClick={() => onOpen('gmail')} aria-label="Gmail details">Details<ForwardIcon /></button>
          {state === 'not_connected' && <button type="button" className="fill" disabled={mail.busy} onClick={() => { onOpen('gmail'); void mail.connect(); }}>Connect Gmail</button>}
          {state === 'connected' && <button type="button" className="fill" onClick={() => onAsk('')}>Try in chat</button>}
        </li>
      </ul>
    </>
  );
}

function Gmail({ mail, onBack, onAsk }: { mail: Mail; onBack: () => void; onAsk: (text: string) => void }) {
  const [leaving, setLeaving] = useState(false);
  const { state, gmail: g, busy, problem, unread } = mail;
  const connected = state === 'connected';
  const disconnect = () => { void mail.disconnect().then(() => setLeaving(false)); };
  const status = state === 'error' ? 'Sign-in did not finish' : GMAIL_LABEL[state];
  return (
    <div className="connector">
      <button className="back" onClick={onBack}><BackIcon />Plugins</button>
      <section className="plugcard" aria-label="Gmail">
        <div className="plughead">
          <GmailLogo size={40} />
          <div className="t">
            <h3>Gmail</h3>
            <p className={`stamp ${connected ? 'ok' : state === 'error' ? 'caution' : 'plain'}`} role="status">
              {state !== 'not_connected' && <StampIcon tone={connected ? 'ok' : state === 'error' ? 'caution' : 'wait'} />}{status}
            </p>
          </div>
          {state === 'not_connected' && <button className="primary" onClick={mail.connect} disabled={busy}>Connect Gmail</button>}
          {state === 'error' && <button className="primary" onClick={mail.connect} disabled={busy}>Open the browser again</button>}
          {state === 'connecting' && <button className="secondary" onClick={mail.cancel} disabled={busy}>Cancel sign-in</button>}
          {connected && <button className="primary" onClick={() => onAsk('')}>Try in chat</button>}
          {state === 'unavailable' && <button className="secondary" onClick={() => void mail.load()}>Check again</button>}
          {/* A saved sign-in that cannot be restored yet can still be removed. */}
          {(connected || (state === 'error' && g!.remembered)) && !leaving && <button className="quiet" onClick={() => setLeaving(true)}>Disconnect…</button>}
        </div>

        {leaving && (connected || state === 'error') && <div className="confirm" role="group" aria-label="Confirm disconnect">
          <p>Disconnect {g!.account ?? 'this account'}? Answers drawn from its mail are erased.</p>
          <div className="buttons"><button className="danger" onClick={disconnect} disabled={busy}>{busy ? 'Disconnecting…' : 'Disconnect'}</button><button className="secondary" autoFocus onClick={() => setLeaving(false)} disabled={busy}>Keep connected</button></div>
        </div>}

        {state === 'unavailable' && <p role="alert">{unread || 'This version of the Kivon service cannot report a Gmail connection.'}</p>}
        {state === 'not_set_up' && <p>This copy of Kivon has no Google app set up, so Gmail cannot be connected. Whoever installed it has to add one first.</p>}
        {state === 'not_connected' && <p>Google’s sign-in page opens in your browser and asks you to allow read-only access.</p>}
        {state === 'connecting' && <p>Finish signing in in your browser. This page updates by itself.</p>}
        {state === 'restoring' && <p>Restoring your saved sign-in. This page updates by itself.</p>}
        {state === 'error' && <p role="alert" className="trouble">{g!.error}</p>}
        {problem && <p role="alert" className="trouble">{problem}</p>}
        {connected && <p>{g!.account ?? 'Address not reported'} · Read only · {g!.remembered ? 'Sign-in remembered on this computer' : 'Sign-in kept until Kivon closes'}</p>}
        {connected && g!.error && <p role="alert" className="trouble">{g!.error}</p>}

        <div className="cols">
          <div><h4>It reads</h4><ul><li><CheckIcon />Sender, date, subject and text of the messages a question needs</li><li><CheckIcon />Names of attachments</li></ul></div>
          <div><h4>It never</h4><ul><li><CloseIcon />Sends, drafts, changes or deletes mail</li><li><CloseIcon />Downloads attachment files</li></ul></div>
        </div>
        <p className="small">Kivon looks through your recent mail and the threads that match your words, and answers by quoting the messages. A question asked of Gmail is searched at Google.</p>
      </section>

      <h4>Ask things like</h4>
      <ul className="examples">
        {GMAIL_EXAMPLES.map(e => {
          const words = e.endsWith(' ') ? `${e}…` : e;
          return <li key={e}>{connected ? <button onClick={() => onAsk(e)}><span>{words}</span><ForwardIcon /></button> : <span>{words}</span>}</li>;
        })}
      </ul>
      {!connected && <p className="hint">These work once Gmail is connected.</p>}
    </div>
  );
}
