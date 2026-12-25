import { useEffect, useState } from 'react';
import type { VoiceState } from '../ipc/contract.ts';
import { heardLine, isMuted, micAction, sending, voiceCaption, type KeptMode } from '../state/voice.ts';
import { MicIcon, MuteIcon, SendIcon, StopIcon } from './icons.tsx';
import { LevelMeter } from './LevelMeter.tsx';

/** The round controls over the light. Each has its own place, so nothing moves when another appears. */
export function VoiceButtons({ stoppable, voice, pressed, before, onStop, onMic, onMute }: { stoppable: boolean; voice: VoiceState; pressed: boolean; before: KeptMode; onStop: () => void; onMic: () => void; onMute: () => void }) {
  const mic = micAction(voice, pressed, before);
  const muted = isMuted(voice), send = sending(voice, pressed);
  const label = mic?.label ?? (!voice.running && voice.starting ? 'Getting voice ready' : 'Talk (starts voice)');
  const recording = voice.running && voice.state === 'activated';
  return (
    <div className="dock" role="toolbar" aria-label="Voice controls">
      <button type="button" onClick={onMute} hidden={false} className={voice.running ? '' : 'absent'} disabled={!voice.running} aria-pressed={muted}
        data-tip={muted ? 'Unmute the microphone' : 'Mute the microphone'} aria-label={muted ? 'Unmute the microphone' : 'Mute the microphone'}><MuteIcon /></button>
      <button type="button" className={`main${send ? ' sending' : ''}`} onClick={onMic} data-tip={label} aria-label={label} aria-pressed={recording} disabled={!voice.running && voice.starting}>{send ? <SendIcon /> : <MicIcon />}</button>
      <button type="button" onClick={onStop} className={stoppable ? '' : 'absent'} disabled={!stoppable} data-tip={recording ? 'Cancel (Esc)' : 'Stop (Esc)'} aria-label={recording ? 'Cancel' : 'Stop'}><StopIcon /></button>
    </div>
  );
}

/** What voice is doing and what it heard. How it listens is chosen in Settings. */
export function VoiceLines({ voice, reduced }: { voice: VoiceState; reduced: boolean }) {
  const missed = voice.running && voice.heard && voice.heard.outcome !== 'taken' ? voice.heard.at : 0;
  const [faded, setFaded] = useState(0);
  useEffect(() => {
    if (!missed) return;
    const timer = window.setTimeout(() => setFaded(missed), 8000);
    return () => clearTimeout(timer);
  }, [missed]);
  const open = voice.running && voice.state === 'activated';
  const [long, setLong] = useState(false);
  // A request is cut at 30 seconds; say so before it happens.
  useEffect(() => {
    if (!open) return setLong(false);
    const timer = window.setTimeout(() => setLong(true), 22000);
    return () => clearTimeout(timer);
  }, [open]);
  return (
    <>
      {voice.running && voice.capture !== false && reduced && voice.level_db !== undefined && <div className="quietmeter"><LevelMeter source="in" label="Microphone level" /></div>}
      <div className="caption">{voiceCaption(voice)}</div>
      {long && <div className="heard missed" role="status">Recording stops at 30 seconds. Finish soon, or send now.</div>}
      {missed !== 0 && missed !== faded && heardLine(voice) && <div className="heard missed" role="status">{heardLine(voice)}</div>}
      {voice.running && voice.state === 'speaking' && <div className="caption">Press Esc or the microphone to interrupt.</div>}
      {voice.running && voice.mode === 'continuous' && <div className="caption">Every word near the microphone is being taken as a request.</div>}
    </>
  );
}
