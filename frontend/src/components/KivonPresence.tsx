import type { OrbState } from '../state/store.ts';
import { Elapsed } from './Elapsed.tsx';

/** What Kivon is doing, in words: a short name, a headline for the empty desk and what to know about it. */
export const WORDS: Record<OrbState, [string, string, string]> = {
  idle: ['Ready', 'What do you need?', 'Ask about your files, your mail or a task.'],
  listening: ['Listening', 'I’m listening.', 'Speak. It sends by itself when you pause.'],
  hearing: ['Listening', 'I can hear you.', 'It sends by itself when you pause.'],
  transcribing: ['Writing it down', 'Writing down what you said.', 'This happens on this computer.'],
  error: ['Microphone problem', 'I can’t hear you.', 'Nothing you say is being taken. Check the microphone under Settings, Voice & audio. Typing still works.'],
  thinking: ['Working', 'Working on it.', 'You can stop at any time.'],
  speaking: ['Speaking', 'Answering.', 'Press Esc or the microphone to interrupt.'],
  interrupted: ['Stopped', 'Stopped.', 'Ready for your next request.'],
  unavailable: ['Not connected', 'Kivon is not running.', 'Nothing can be asked until it is. This window connects by itself.'],
  connecting: ['Starting', 'Starting Kivon…', 'This takes a few seconds.'],
  starting: ['Getting voice ready', 'Getting voice ready…', 'The speech models are loading. Not listening yet. Typing works meanwhile.'],
};

export interface Suggestion { label: string; run: () => void }
/** The library as far as it is known: empty, or files still being read by an import started here. */
export interface LibraryState { empty: boolean; reading: { done: number; total: number } | null; choosing: boolean; add: (folder: boolean) => void }

/** The desk with nothing on it yet. */
export function KivonPresence({ mode, partial, suggestions, since, library, noModel, onCancelStart, onVoiceSettings, onLibrary }: { noModel: boolean; onLibrary: () => void; mode: OrbState; partial: string; suggestions: Suggestion[]; since: number; library: LibraryState; onCancelStart: () => void; onVoiceSettings: () => void }) {
  const [state, headline, hint] = WORDS[mode];
  // Why, and the way out, are in the notice about the model below.
  if (mode === 'idle' && noModel) {
    return (
      <>
        <h1 className="headline">I can’t answer right now.</h1>
        <p className="under">Nothing can be asked until a model is available. Your files are safe and you can still open them.</p>
        <div className="next"><button onClick={onLibrary}>Open the Library</button></div>
      </>
    );
  }
  if (mode === 'idle' && library.reading) {
    const { done, total } = library.reading;
    return (
      <>
        <h1 className="headline">Still reading your files.</h1>
        <p className="under">{total ? `${done} of ${total} done. ` : ''}You can ask now, but answers may miss what is not read yet.</p>
        {total > 0 && <progress className="reading" max={total} value={done} aria-label="Files read" />}
      </>
    );
  }
  if (mode === 'idle' && library.empty) {
    return (
      <>
        <h1 className="headline">There’s nothing to search yet.</h1>
        <p className="under">Add files or a folder and Kivon reads them on this computer. You can also drag them onto the window.</p>
        <div className="next">
          <button onClick={() => library.add(false)} disabled={library.choosing}>Add files</button>
          <button onClick={() => library.add(true)} disabled={library.choosing}>Add a folder</button>
        </div>
      </>
    );
  }
  return (
    <>
      {mode !== 'idle' && <p className="working-now" role="status"><i aria-hidden="true" />{state}{mode === 'starting' && since > 0 && <Elapsed since={since} />}</p>}
      <h1 className="headline">{headline}</h1>
      {partial ? <p className="live">{partial}</p> : <p className="under">{hint}</p>}
      {mode === 'idle' && <div className="chips">{suggestions.map(s => <button key={s.label} onClick={s.run}>{s.label}</button>)}</div>}
      {mode === 'starting' && <div className="next"><button onClick={onCancelStart}>Cancel</button></div>}
      {mode === 'error' && <div className="next"><button onClick={onVoiceSettings}>Voice settings</button></div>}
    </>
  );
}
