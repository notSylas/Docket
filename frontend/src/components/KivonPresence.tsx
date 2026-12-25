import type { OrbState } from '../state/store.ts';
import { Dots } from './Dots.tsx';

const WORDS: Record<OrbState, [string, string, string]> = {
  idle: ['Standby', 'Ready when you are.', 'Ask a question, explore your knowledge, or give me a task.'],
  listening: ['Listening', 'I’m listening.', 'Speak. It sends by itself when you pause.'],
  hearing: ['Speech detected', 'I can hear you.', 'It sends by itself when you pause.'],
  transcribing: ['Transcribing', 'Writing down what you said.', 'Speech recognition runs on this computer.'],
  error: ['Voice problem', 'Voice needs attention.', 'Open Settings, then Voice & Audio. Typing still works.'],
  thinking: ['Working', 'Working on your request.', 'Resolving the request and finding relevant context.'],
  speaking: ['Speaking', 'Here’s what I found.', 'Stop the response at any time.'],
  interrupted: ['Interrupted', 'Stopped.', 'Ready for your next request.'],
  unavailable: ['Unavailable', 'The assistant is not running.', 'This window will connect as soon as it is.'],
};

const SUGGEST = [['Today’s weather', 'What is the weather today in '], ['Summarise a document', 'Summarise '], ['Remind me later', 'Remind me to ']];
const greeting = () => { const h = new Date().getHours(); return h < 12 ? 'Good morning.' : h < 17 ? 'Good afternoon.' : 'Good evening.'; };

export function KivonPresence({ mode, partial, onSuggest }: { mode: OrbState; partial: string; onSuggest: (text: string) => void }) {
  const [state, headline, hint] = WORDS[mode];
  return (
    <>
      <div className="state" role="status">{mode === 'transcribing' ? <Dots order="sweep" /> : mode === 'thinking' ? <Dots order="ring" /> : <i />}<span>{state}</span></div>
      {mode === 'idle' ? (
        <>
          <h1 className="headline">{greeting()}<em>What’s on your mind?</em></h1>
          <div className="chips">{SUGGEST.map(([label, text]) => <button key={label} onClick={() => onSuggest(text)}>{label}</button>)}</div>
        </>
      ) : (
        <>
          <h1 className="headline">{headline}</h1>
          {partial ? <p className="live" aria-live="polite">{partial}</p> : <p className="hint">{hint}</p>}
        </>
      )}
    </>
  );
}
