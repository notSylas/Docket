import { useEffect, useState } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { Models, Reasoning } from '../ipc/contract.ts';
import { answering, chosen, levelFor, levelOptions, size } from '../state/model.ts';
import { Row } from './SettingsPanel.tsx';

/** Which model answers. `fallback` is the model the service named elsewhere, for when the list cannot be read. */
export function ModelChoice({ fallback }: { fallback: string | null }) {
  const [state, setState] = useState<Models | null>(null);
  const [model, setModel] = useState('');
  const [level, setLevel] = useState('auto');
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState('');
  const load = () => bridge.models().then(next => {
    setState(next);
    setModel(chosen(next).model);
    setLevel(chosen(next).reasoning);
    setError('');
  }, e => setError(String(e)));
  useEffect(() => { load(); }, []);

  if (!state) return error ? <p className="note" role="alert">{error}</p> : <p className="note">Reading the installed models…</p>;
  const service = state.service;
  const current = service?.current.model ?? fallback;
  const list = answering(service?.models ?? []);
  const picked = list.find(m => m.name === model);
  const levels = picked?.reasoning_levels ?? [];
  const reasoning: Reasoning = levelFor(level, levels);
  const planner = state.saved?.planner;
  const waiting = state.saved?.model != null && service != null && state.saved.model !== service.current.model
    || state.saved?.reasoning != null && service != null && state.saved.reasoning !== service.current.reasoning;
  const problem = !service ? state.problem ?? 'Kivon is not running.'
    : !service.reachable ? service.error ?? 'The model server cannot be reached.'
    : list.length === 0 ? 'The model server has no model that can answer questions.' : '';
  const save = async () => {
    setError('');
    setSaved(false);
    try {
      const next = await bridge.saveModel(model, reasoning);
      setState({ ...state, saved: next });
      setLevel(reasoning);
      setSaved(true);
    } catch (e) { setError(String(e)); }
  };
  const edit = (change: () => void) => { change(); setSaved(false); setError(''); };
  return (
    <div className="choice">
      {current && <Row title="Model in use" help={!service ? undefined : service.remote
        ? `Runs on another computer (${service.endpoint}): your questions and passages from your documents are sent to it.`
        : 'Runs on this computer.'}>
        <span className="value">{current}</span>
      </Row>}
      {problem && <>
        <p className="note" role="alert">{problem} The model cannot be changed until the list of installed models can be read.</p>
        <button className="secondary" onClick={load}>Try again</button>
      </>}
      {!problem && <>
        <Row title="Answer model" help="Answers questions about your documents and holds the conversation. One model at a time.">
          <select aria-label="Answer model" value={picked ? model : ''} onChange={e => edit(() => setModel(e.target.value))}>
            {!picked && <option value="" disabled>{model ? `${model} (not installed)` : 'Choose a model'}</option>}
            {list.map(m => <option key={m.name} value={m.name}>{[m.name, size(m.size_bytes)].filter(Boolean).join(' · ')}</option>)}
          </select>
        </Row>
        {picked && <Row title="Reasoning" help={levels.length === 0 ? 'This model does not offer a reasoning setting.'
          : `Thinking before answering. More is slower.${levels.includes('off') ? '' : ' This model cannot switch it off.'}`}>
          {levels.length > 0 && <select aria-label="Reasoning" value={reasoning} onChange={e => edit(() => setLevel(e.target.value))}>
            {levelOptions(levels).map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select>}
        </Row>}
      </>}
      {service && <Row title="Search model" help="Indexes and searches your documents. It is not changed here: another one means indexing every document again.">
        <span className="value">{service.current.embed_model}</span>
      </Row>}
      {!problem && <button className="secondary" onClick={save} disabled={!picked}>Save model choice</button>}
      {error && <p className="note" role="alert">{error}</p>}
      {saved && <p className="note">Saved. It applies when Kivon next starts: quit Kivon and open it again.</p>}
      {!saved && waiting && <p className="note">Saved choice: {state.saved?.model ?? service?.current.model}{state.saved?.reasoning ? `, reasoning ${state.saved.reasoning}` : ''}. It applies when Kivon next starts; if it still differs then, a setting on this computer is overriding it.</p>}
      {planner && planner !== model && <p className="note">The settings file also names {planner} for conversation (DOCKET_KERNEL_MODEL), and that stays in force.</p>}
    </div>
  );
}
