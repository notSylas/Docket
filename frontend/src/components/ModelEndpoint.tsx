import { useEffect, useState, type FormEvent } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { Endpoint } from '../ipc/contract.ts';

export function ModelEndpoint() {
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
  return (
    <div className="section endpoint">
      <div className="section-title">Model endpoint</div>
      <div className="item">
        <p>The address of the model server on this computer. Questions and passages from your documents are sent to it.</p>
        <form onSubmit={save}>
          <label className="field">Address
            <input value={text} onChange={e => { setText(e.target.value); setSaved(false); setError(''); }} spellCheck={false} autoComplete="off" aria-label="Model endpoint address" />
          </label>
          <div className="buttons"><button type="submit" className="secondary">Save address</button></div>
        </form>
        {error && <p role="alert">{error}</p>}
        {saved && !differs && <p>Saved. {endpoint?.running ? 'The running service already uses this address.' : 'It applies when the service starts.'}</p>}
        {mismatch && !differs && <p>The running service uses {endpoint.running}, set in its environment. Nothing has been saved here.</p>}
        {differs && <p>{saved ? 'Saved. ' : ''}The running service keeps its old address, {endpoint.running}. The saved address applies when the service next starts: close Docket and start it again. If it still differs then, OLLAMA_HOST set in the environment is overriding it.</p>}
      </div>
    </div>
  );
}
