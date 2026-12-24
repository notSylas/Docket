import type { Readiness, VoiceCommand, VoiceState } from '../ipc/contract.ts';
import { voiceCaption } from '../state/voice.ts';

const CHOICES: [VoiceCommand, string, string, string][] = [
  ['mode wake', 'wake', 'Wake phrase', 'Only the wake phrase starts a request. The default.'],
  ['mode ptt', 'ptt', 'Push-to-talk', 'Nothing is listened to until you press the microphone.'],
  ['mode continuous', 'continuous', 'Continuous (2 minutes)', 'Everything said is taken as a request, then it goes back by itself.'],
  ['mode off', 'off', 'Off', 'The microphone is not used.'],
];

export function VoiceSettings({ voice, readiness, send, problem }: { voice: VoiceState; readiness: Readiness | null; send: (c: VoiceCommand) => void; problem: string }) {
  const install = readiness?.features.find(f => f.id === 'voice' && f.status === 'needs_install');
  return (
    <div className="section">
      <div className="section-title">Voice listening</div>
      <div className="item">
        <strong>{voiceCaption(voice)}</strong>
        {!voice.running && <p>Voice is optional and stays off until you start it: docket-voice, in a terminal.</p>}
        {!voice.running && install && <p>Voice is not installed on this computer. In a terminal: {install.action}</p>}
        <div className="buttons" role="group" aria-label="Listening mode">
          {CHOICES.map(([command, mode, label]) => (
            <button key={mode} className="secondary" disabled={!voice.running} aria-pressed={voice.running && voice.mode === mode} onClick={() => send(command)}>{label}</button>
          ))}
        </div>
        {CHOICES.map(([, mode, label, note]) => <p key={mode}>{label}: {note}</p>)}
        <p>Voice never approves an action. Anyone near the microphone who says the wake phrase is heard.</p>
        {problem && <p role="alert">{problem}</p>}
      </div>
    </div>
  );
}
