import { useEffect, useState, type FormEvent } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { Endpoint } from '../ipc/contract.ts';
import { RestartButton } from './ModelHelp.tsx';
import { Row } from './SettingsPanel.tsx';

export function ModelEndpoint({ restart, busy }: { restart: boolean; busy: boolean }) {
  const [endpoint, setEndpoint] = useState<Endpoint | null>(null);
  const [text, setText] = useState('');
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    bridge.endpoint().then(e => { setEndpoint(e); setText(e.saved === null && e.running !== null ? e.running : e.effective); }, e => setError(String(e)));
  }, []);
  const save = async (event: FormEvent) => {
    event.preventDefault();
    setError('');
    setSaved(false);
    try {
      const next = await bridge.saveEndpoint(text);
      setEndpoint(next);
      setText(next.effective);
      setSaved(true);
    } catch (e) { setError(String(e)); }
  };
  const mismatch = endpoint?.running != null && endpoint.running !== endpoint.effective;
  const differs = mismatch && endpoint.saved !== null;
  const remote = endpoint?.remote || (endpoint?.remote_allowed === true && text.trim().startsWith('https://'));
  return (
    <div className="endpoint">
      <Row title="Model server address" help="Where the model runs. Your questions and passages from your documents are sent to it. Leave it unless someone set up another one." />
      <form onSubmit={save}>
        <input value={text} onChange={e => { setText(e.target.value); setSaved(false); setError(''); }} spellCheck={false} autoComplete="off" aria-label="Model server address" />
        <button type="submit" className="secondary">Save address</button>
      </form>
      {remote && <p className="note" role="alert">This address is another computer: your questions and passages from your documents leave this computer and are sent to it.</p>}
      {endpoint?.remote && !endpoint.remote_allowed && <p className="note" role="alert">Kivon will refuse this address until it is allowed with: docket-provider allow-remote on.</p>}
      {error && <p className="note" role="alert">{error}</p>}
      {saved && !differs && <p className="note">Saved. {endpoint?.running ? 'Kivon already uses this address.' : 'It applies when Kivon next starts.'}</p>}
      {mismatch && !differs && <p className="note">Kivon is using {endpoint.running}, set elsewhere on this computer. Nothing has been saved here.</p>}
      {differs && <p className="note">{saved ? 'Saved. ' : ''}Kivon is still using {endpoint.running}. If it still differs after a restart, a setting on this computer is overriding it.</p>}
      {differs && <div className="note way"><RestartButton restart={restart} busy={busy} /></div>}
    </div>
  );
}
