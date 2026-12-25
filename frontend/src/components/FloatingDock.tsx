import type { VoiceState } from '../ipc/contract.ts';
import { heardLine, micAction, voiceCaption } from '../state/voice.ts';
import { KeyboardIcon, MicIcon, MuteIcon, StopIcon } from './icons.tsx';

/** The voice controls, inside the composer. */
export function VoiceButtons({ busy, talking, onStop, onType, voice, onMic, onMute }: { busy: boolean; talking: boolean; onStop: () => void; onType: () => void; voice: VoiceState; onMic: () => void; onMute: () => void }) {
  const mic = micAction(voice);
  const muted = voice.running && (voice.mode === 'off' || voice.state === 'disabled');
  return (
    <div className="dock" role="toolbar" aria-label="Response controls">
      <button type="button" onClick={onType} data-tip="Type a request" aria-label="Type a request"><KeyboardIcon /></button>
      <button type="button" onClick={onStop} disabled={!busy && !talking} data-tip="Stop response (Esc)" aria-label="Stop response"><StopIcon /></button>
      {voice.running && !muted && voice.mode === 'ptt' && <button type="button" onClick={onMute} data-tip="Mute the microphone" aria-label="Mute the microphone"><MuteIcon /></button>}
      <button type="button" className="main" onClick={onMic} data-tip={mic?.label ?? 'Start voice (push-to-talk)'} aria-label={mic?.label ?? 'Start voice'} disabled={!voice.running && voice.starting}><MicIcon /></button>
    </div>
  );
}

/** What voice is doing, what it heard, and whether it listens for the wake phrase. */
export function VoiceLines({ voice, onWake }: { voice: VoiceState; onWake: (on: boolean) => void }) {
  const muted = voice.running && (voice.mode === 'off' || voice.state === 'disabled');
  return (
    <>
      <div className="caption">{voiceCaption(voice)}</div>
      {heardLine(voice) && <div className={`heard${voice.running && voice.heard?.outcome === 'taken' ? '' : ' missed'}`} role="status">{heardLine(voice)}</div>}
      {voice.running && !muted && voice.mode !== 'continuous' && (
        <label className="caption choose"><input type="checkbox" checked={voice.mode === 'wake'} onChange={e => onWake(e.target.checked)} /><span>Listen for “Hey Kivon” (keeps the microphone on)</span></label>
      )}
      {voice.running && voice.mode === 'continuous' && <div className="caption">Every word near the microphone is being taken as a request.</div>}
    </>
  );
}
