import type { VoiceState } from '../ipc/contract.ts';
import { micAction, voiceCaption } from '../state/voice.ts';
import { KeyboardIcon, MicIcon, MuteIcon, StopIcon } from './icons.tsx';

export function FloatingDock({ busy, talking, onStop, onType, voice, onMic, onMute }: { busy: boolean; talking: boolean; onStop: () => void; onType: () => void; voice: VoiceState; onMic: () => void; onMute: () => void }) {
  const mic = micAction(voice);
  const muted = voice.running && (voice.mode === 'off' || voice.state === 'disabled');
  return (
    <>
      <div className="dock" role="toolbar" aria-label="Response controls">
        <button onClick={onStop} disabled={!busy && !talking} title="Stop response (Esc)" aria-label="Stop response"><StopIcon /></button>
        <button className="main" onClick={onMic} title={mic?.label ?? 'Start voice (push-to-talk)'} aria-label={mic?.label ?? 'Start voice'} disabled={!voice.running && voice.starting}><MicIcon /></button>
        {voice.running && !muted && voice.mode === 'ptt' && <button onClick={onMute} title="Mute the microphone" aria-label="Mute the microphone"><MuteIcon /></button>}
        <button onClick={onType} title="Type a request" aria-label="Type a request"><KeyboardIcon /></button>
      </div>
      <div className="caption">{voiceCaption(voice)}</div>
      {voice.running && voice.mode === 'continuous' && <div className="caption">Every word near the microphone is being taken as a request.</div>}
    </>
  );
}
