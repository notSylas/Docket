import type { OrbState } from '../state/store.ts';
import { Dots } from './Dots.tsx';
import { Elapsed } from './Elapsed.tsx';

const WORDS: Record<OrbState, [string, string, string]> = {
  idle: ['Ready', 'Ready when you are.', ''],
  listening: ['Listening', 'I’m listening.', 'Speak. It sends by itself when you pause.'],
  hearing: ['Listening', 'I can hear you.', 'It sends by itself when you pause.'],
  transcribing: ['Writing it down', 'Writing down what you said.', 'This happens on this computer.'],
  error: ['Microphone problem', 'I can’t hear you.', 'Check the microphone in Settings, under Voice & audio. Typing still works.'],
  thinking: ['Working', 'Working on it.', 'You can stop at any time.'],
  speaking: ['Speaking', 'Answering.', 'Press Esc or the microphone to interrupt.'],
  interrupted: ['Stopped', 'Stopped.', 'Ready for your next request.'],
  unavailable: ['Not connected', 'Kivon is not running.', 'This window connects as soon as it is.'],
  connecting: ['Starting', 'Starting Kivon…', 'This takes a few seconds.'],
  starting: ['Getting voice ready', 'Getting voice ready…', 'The speech models are loading. Not listening yet. Typing works meanwhile.'],
};

export interface Suggestion { label: string; run: () => void }
const greeting = () => { const h = new Date().getHours(); return h < 12 ? 'Good morning.' : h < 17 ? 'Good afternoon.' : 'Good evening.'; };

export function KivonPresence({ mode, partial, suggestions, since, onCancelStart }: { mode: OrbState; partial: string; suggestions: Suggestion[]; since: number; onCancelStart: () => void }) {
  const [state, headline, hint] = WORDS[mode];
  const busy = mode === 'thinking' || mode === 'connecting' || mode === 'starting';
  return (
    <>
      <div className="state" role="status">{mode === 'transcribing' ? <Dots order="sweep" /> : busy ? <Dots order="ring" /> : <i />}<span>{state}</span>{(mode === 'thinking' || mode === 'starting') && since > 0 && <Elapsed since={since} />}</div>
      {mode === 'idle' ? (
        <>
          <h1 className="headline">{greeting()}<em>What’s on your mind?</em></h1>
          <div className="chips">{suggestions.map(s => <button key={s.label} onClick={s.run}>{s.label}</button>)}</div>
        </>
      ) : (
        <>
          <h1 className="headline">{headline}</h1>
          {partial ? <p className="live">{partial}</p> : <p className="hint">{hint}</p>}
          {mode === 'starting' && <div className="fix"><button onClick={onCancelStart}>Cancel</button></div>}
        </>
      )}
    </>
  );
}
