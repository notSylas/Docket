import type { OrbState } from '../state/store.ts';
import { Dots } from './Dots.tsx';
import { VoiceOrb } from './VoiceOrb.tsx';

const WORDS: Record<OrbState, [string, string, string]> = {
  idle: ['Standby', 'Ready when you are.', 'Ask a question, explore your knowledge, or give me a task.'],
  listening: ['Listening', 'I’m listening.', 'The microphone is open. Speak, or switch to typing.'],
  hearing: ['Speech detected', 'I can hear you.', 'Carry on; finish when you are done.'],
  transcribing: ['Transcribing', 'Writing down what you said.', 'Speech recognition runs on this computer.'],
  error: ['Voice problem', 'Voice needs attention.', 'Open Settings, then Voice & Audio. Typing still works.'],
  thinking: ['Working', 'Working on your request.', 'Resolving the request and finding relevant context.'],
  speaking: ['Speaking', 'Here’s what I found.', 'Stop the response at any time.'],
  interrupted: ['Interrupted', 'Stopped.', 'Ready for your next request.'],
  unavailable: ['Unavailable', 'The assistant is not running.', 'This window will connect as soon as it is.'],
};

export function KivonPresence(props: { mode: OrbState; reduced: boolean; suspended: boolean; low: boolean; onSlow: () => void }) {
  const [state, headline, hint] = WORDS[props.mode];
  return (
    <>
      <div className="state" role="status">{props.mode === 'transcribing' ? <Dots order="sweep" /> : props.mode === 'thinking' ? <Dots order="ring" /> : <i />}<span>{state}</span></div>
      <VoiceOrb {...props} />
      <h1 className="headline">{headline}</h1>
      <p className="hint">{hint}</p>
    </>
  );
}
