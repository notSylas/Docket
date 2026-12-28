import { useState } from 'react';
import { bridge } from '../ipc/bridge.ts';
import { size } from '../state/model.ts';
import { CopyButton } from './ConversationWorkspace.tsx';
import { StampIcon } from './icons.tsx';
import type { ModelState } from './useModels.ts';

/** Restarting closes this window, so it waits while something is being answered or added. */
export function RestartButton({ restart, busy }: { restart: boolean; busy: boolean }) {
  const [problem, setProblem] = useState('');
  if (!restart) return <span>Quit Kivon (from its icon at the top of the screen) and open it again to use it.</span>;
  return (
    <>
      <button className="act" onClick={() => bridge.restart().catch(e => setProblem(String(e)))} disabled={busy}>Restart Kivon now</button>
      {busy && <span>Available when the current work is finished.</span>}
      {problem && <span role="alert">{problem}</span>}
    </>
  );
}

/** Says why no question can be answered, and offers the way out. */
export function ModelHelp({ models, busy, onLibrary }: { models: ModelState; busy: boolean; onLibrary?: () => void }) {
  const { trouble, state, checking, refresh, save } = models;
  const [picked, setPicked] = useState('');
  const [problem, setProblem] = useState('');
  if (!trouble) return null;
  const choice = trouble.choices.find(m => m.name === picked)?.name ?? trouble.choices[0]?.name ?? '';
  return (
    <section className={`modelhelp${onLibrary ? ' whole' : ''}`} role="alert" aria-label="Model problem">
      {onLibrary && <p className="stamp caution"><StampIcon tone="caution" />Model not ready</p>}
      <h2>{trouble.title}</h2>
      <p>{trouble.text}</p>
      {trouble.waiting
        ? <div className="way"><span>You chose {trouble.waiting}.</span><RestartButton restart={state?.restart === true} busy={busy} /></div>
        : choice && <div className="way">
          <select aria-label="Installed model" value={choice} onChange={e => setPicked(e.target.value)}>
            {trouble.choices.map(m => <option key={m.name} value={m.name}>{[m.name, size(m.size_bytes)].filter(Boolean).join(' · ')}</option>)}
          </select>
          <button className="act" onClick={() => save(choice, 'auto').then(() => setProblem(''), e => setProblem(String(e)))}>Use this model</button>
        </div>}
      {trouble.commands.map(command => <div className="way" key={command}><code>{command}</code><CopyButton text={command} label={`Copy ${command}`} /></div>)}
      <div className="way"><button className="act primary" onClick={() => void refresh()} disabled={checking}>{checking ? 'Checking…' : 'Check again'}</button>{onLibrary && <button className="act" onClick={onLibrary}>Open Library</button>}</div>
      {problem && <p role="alert">{problem}</p>}
    </section>
  );
}
