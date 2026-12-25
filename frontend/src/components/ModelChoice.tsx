import { useEffect, useState } from 'react';
import type { Reasoning } from '../ipc/contract.ts';
import { answering, chosen, levelFor, levelOptions, size } from '../state/model.ts';
import { RestartButton } from './ModelHelp.tsx';
import { Row } from './SettingsPanel.tsx';
import type { ModelState } from './useModels.ts';

/** Which model answers. `fallback` is the model the service named elsewhere, for when the list cannot be read. */
export function ModelChoice({ models, fallback, busy }: { models: ModelState; fallback: string | null; busy: boolean }) {
  const { state, checking, refresh } = models;
  // What the person has picked here; until then the saved or running choice is shown, however often the list is read.
  const [pickedModel, setModel] = useState<string | null>(null);
  const [pickedLevel, setLevel] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState('');
  // Opening this page reads the list afresh.
  useEffect(() => { void refresh(); }, [refresh]);

  if (!state) return models.error ? <p className="note" role="alert">{models.error}</p> : <p className="note">Reading the installed models…</p>;
  const model = pickedModel ?? chosen(state).model;
  const level = pickedLevel ?? chosen(state).reasoning;
  const service = state.service;
  const current = service?.current.model ?? fallback;
  const list = answering(service?.models ?? []);
  const picked = list.find(m => m.name === model);
  const levels = picked?.reasoning_levels ?? [];
  const reasoning: Reasoning = levelFor(level, levels);
  const planner = state.saved?.planner;
  const waiting = service != null && (state.saved?.model != null && state.saved.model !== service.current.model
    || state.saved?.reasoning != null && state.saved.reasoning !== service.current.reasoning);
  const problem = !service ? state.problem ?? 'Kivon is not running.'
    : !service.reachable ? service.error ?? 'The model server cannot be reached.'
    : list.length === 0 ? 'The model server has no model that can answer questions.' : '';
  const save = async () => {
    setError('');
    setSaved(false);
    try {
      await models.save(model, reasoning);
      setModel(model);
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
      {/* A silent server is already said above, with the way out. */}
      {problem && models.trouble?.kind !== 'server' && <>
        <p className="note" role="alert">{problem} The model cannot be changed until the list of installed models can be read.</p>
        <button className="secondary" onClick={() => void refresh()} disabled={checking}>Try again</button>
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
      {!problem && <div className="pair">
        <button className="secondary" onClick={save} disabled={!picked}>Save model choice</button>
        <button className="secondary" onClick={() => void refresh()} disabled={checking}>{checking ? 'Looking…' : 'Refresh list'}</button>
      </div>}
      {error && <p className="note" role="alert">{error}</p>}
      {(saved || waiting) && <div className="note way">
        <span>{saved ? 'Saved.' : `Saved choice: ${state.saved?.model ?? service?.current.model}${state.saved?.reasoning ? `, reasoning ${state.saved.reasoning}` : ''}.`}{waiting && !saved ? ' If it still differs after a restart, a setting on this computer is overriding it.' : ''}</span>
        {waiting && <RestartButton restart={state.restart} busy={busy} />}
      </div>}
      {planner && planner !== model && <p className="note">The settings file also names {planner} for conversation (DOCKET_KERNEL_MODEL), and that stays in force.</p>}
    </div>
  );
}
