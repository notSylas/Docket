import type { VoiceState } from '../ipc/contract.ts';
import { micAction, voiceCaption } from '../state/voice.ts';
import { KeyboardIcon, MicIcon, StopIcon } from './icons.tsx';

export function FloatingDock({ busy, onStop, onType, voice, onMic }: { busy: boolean; onStop: () => void; onType: () => void; voice: VoiceState; onMic: () => void }) {
  const mic = micAction(voice);
  const talking = voice.running && ['processing', 'speaking'].includes(voice.state);
  return (
    <>
      <div className="dock" role="toolbar" aria-label="Response controls">
        <button onClick={onStop} disabled={!busy && !talking} title="Stop response (Esc)" aria-label="Stop response"><StopIcon /></button>
        <button className="main" onClick={onMic} disabled={!mic} title={mic?.label ?? 'Voice is not running'} aria-label={mic?.label ?? 'Voice, unavailable'}><MicIcon /></button>
        <button onClick={onType} title="Type a request" aria-label="Type a request"><KeyboardIcon /></button>
      </div>
      <div className="caption">{voiceCaption(voice)}</div>
      {voice.running && voice.mode === 'continuous' && <div className="caption">Every word near the microphone is being taken as a request.</div>}
    </>
  );
}
