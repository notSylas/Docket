// Settings → Voice & Audio: what is connected, what the microphone is doing, and tests of the whole audio path.
import { useCallback, useEffect, useRef, useState } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { AudioDevice, Readiness, VoiceCommand, VoiceDiagnosis, VoiceState, VoiceTestEvent } from '../ipc/contract.ts';
import { levels } from '../state/levels.ts';
import { voiceCaption } from '../state/voice.ts';
import { LevelMeter } from './LevelMeter.tsx';

const CHOICES: [VoiceCommand, string, string, string][] = [
  ['mode ptt', 'ptt', 'Push-to-talk', 'Nothing is listened to until you press the microphone. The default from this window.'],
  ['mode wake', 'wake', 'Wake phrase', 'The microphone stays on; only “Hey Kivon …” starts a request.'],
  ['mode continuous', 'continuous', 'Continuous (2 minutes)', 'Everything said is taken as a request, then it goes back by itself.'],
  ['mode off', 'off', 'Muted', 'Nothing is listened to. The program keeps the device open and discards what arrives.'],
];

interface Test { kind: 'mic' | 'speaker'; running: boolean; step: string; transcript?: string; problem?: string; quiet?: boolean }

function progress(test: Test, e: VoiceTestEvent): Test {
  switch (e.event) {
    case 'recording': return { ...test, step: `Recording for ${e.seconds} seconds: say something now.` };
    case 'recorded': return { ...test, quiet: e.quiet, step: 'Recorded.' };
    case 'playing': return { ...test, step: test.kind === 'mic' ? 'Playing your recording back…' : e.what === 'voice' ? 'Speaking a test sentence…' : 'Playing a tone…' };
    case 'synthesising': return { ...test, step: 'Starting the speaking voice…' };
    case 'transcribing': return { ...test, step: 'Transcribing on this computer…' };
    case 'transcript': return { ...test, transcript: e.text };
    case 'error': return { ...test, problem: e.message };
    case 'done': return { ...test, running: false, step: test.problem ? 'Finished with a problem.' : 'Finished.' };
    default: return test;
  }
}

function DevicePicker({ label, devices, saved, onPick, disabled }: { label: string; devices: AudioDevice[]; saved: string | null; onPick: (id: string | null) => void; disabled: boolean }) {
  const chosen = devices.find(d => d.id === saved);
  const automatic = devices.find(d => d.default);
  const used = saved ? chosen : automatic;
  return (
    <>
      <label className="field">{label}
        <select value={saved ?? ''} disabled={disabled} onChange={e => onPick(e.target.value || null)}>
          <option value="">Automatic{automatic ? `: ${automatic.name}` : ' (system default)'}</option>
          {devices.map(d => <option key={d.id} value={d.id}>{d.name}</option>)}
          {saved && !chosen && <option value={saved}>Disconnected device</option>}
        </select>
      </label>
      {devices.length === 0 && <p role="alert">No {label.toLowerCase()} was found. Connect one; this list updates by itself.</p>}
      {saved && !chosen && devices.length > 0 && <p role="alert">The selected {label.toLowerCase()} is disconnected. Reconnect it, or choose another.</p>}
      {used?.muted && <p role="alert">{used.name} is muted in the system sound settings.</p>}
    </>
  );
}

export function VoiceSettings({ voice, readiness, send, problem, onBack }: { voice: VoiceState; readiness: Readiness | null; send: (c: VoiceCommand) => void; problem: string; onBack: () => void }) {
  const [found, setFound] = useState<VoiceDiagnosis | null>(null);
  const [failure, setFailure] = useState('');
  const [test, setTest] = useState<Test | null>(null);
  const [restart, setRestart] = useState(false);
  const testing = useRef(false);
  testing.current = test?.running === true;

  const look = useCallback(() => bridge.voiceDiagnose().then(setFound, e => setFailure(String(e))), []);
  // Devices are looked for again while the screen is open, so plugging and unplugging shows.
  useEffect(() => {
    look();
    const timer = window.setInterval(() => { if (!document.hidden) look(); }, 3000);
    return () => { clearInterval(timer); if (testing.current) bridge.stopVoiceTest(); };
  }, [look]);

  const act = (what: Promise<unknown>) => { setFailure(''); what.then(look, e => setFailure(String(e))); };
  const pick = (mic: string | null, speaker: string | null) => {
    setRestart(voice.running);
    act(bridge.saveVoiceDevices(mic, speaker));
  };
  const run = (kind: 'mic' | 'speaker') => {
    setFailure('');
    setTest({ kind, running: true, step: 'Opening the device…' });
    bridge.voiceTest(kind, e => {
      if (e.event === 'level') levels.in = e.db;
      else if (e.event === 'output') levels.out = e.db;
      else {
        levels.in = levels.out = undefined;
        setTest(t => t && progress(t, e));
      }
    }).then(
      () => setTest(t => t && { ...t, running: false }),
      e => setTest(t => t && { ...t, running: false, problem: String(e), step: 'Failed.' }),
    ).finally(() => { levels.in = levels.out = undefined; });
  };
  const stopTest = () => bridge.stopVoiceTest().then(() => setTest(t => t && { ...t, running: false, step: 'Stopped.', problem: undefined }));

  const install = readiness?.features.find(f => f.id === 'voice' && f.status === 'needs_install');
  const missing = found?.components.filter(c => !c.ok) ?? [];
  const mine = voice.started_here === true;
  const service = voice.running ? `Connected${mine ? '' : ' (started outside this window)'}` : voice.starting ? 'Starting: loading speech models' : voice.problem ? 'Stopped unexpectedly' : 'Not connected';
  const capture = !voice.running ? 'Not capturing' : voice.capture === undefined ? 'Unknown (older voice program)' : !voice.capture ? 'No audio arriving'
    : voice.mode === 'off' || voice.state === 'disabled' ? 'Device open, audio discarded' : voice.level_db === undefined ? 'Device open, not listening' : 'Listening to the microphone';

  return (
    <div>
      <div className="buttons"><button className="secondary" onClick={onBack}>← Settings</button></div>

      <div className="section">
        <div className="section-title">Voice service</div>
        <div className="item">
          <div className="row"><strong>{service}</strong><span className="tag">{voiceCaption(voice)}</span></div>
          <p>Microphone capture: {capture}</p>
          <p>Permission: this computer has no per-app microphone prompt. Access is proven by the test below.</p>
          {voice.running && voice.error && <p role="alert">{voice.error.message}</p>}
          {!voice.running && voice.problem && <p role="alert">{voice.problem}</p>}
          {!voice.running && install && <p>Voice is not installed on this computer. In a terminal: {install.action}</p>}
          <div className="buttons">
            {!voice.running && !voice.starting && <button className="secondary" onClick={() => act(bridge.startVoice())} disabled={found?.installed === false}>Start voice (push-to-talk)</button>}
            {mine && <button className="secondary" onClick={() => { setRestart(false); act(bridge.stopVoice()); }}>Stop voice</button>}
            {voice.running && <button className="secondary" onClick={() => send('x')}>Interrupt</button>}
          </div>
          {voice.running && <LevelMeter source="in" label="Microphone level (live)" />}
        </div>
      </div>

      <div className="section">
        <div className="section-title">Listening mode</div>
        <div className="item">
          <div className="buttons" role="group" aria-label="Listening mode">
            {CHOICES.map(([command, mode, label]) => (
              <button key={mode} className="secondary" disabled={!voice.running} aria-pressed={voice.running && voice.mode === mode} onClick={() => send(command)}>{label}</button>
            ))}
          </div>
          {CHOICES.map(([, mode, label, note]) => <p key={mode}>{label}: {note}</p>)}
          <p>Voice never approves an action.</p>
          {problem && <p role="alert">{problem}</p>}
        </div>
      </div>

      <div className="section">
        <div className="section-title">Devices</div>
        <div className="item">
          {!found && <p>Looking for audio devices…</p>}
          {found?.problem && <p role="alert">{found.problem}</p>}
          {found && found.installed && !found.audio_server && <p role="alert">The sound server is not answering (PipeWire or PulseAudio).</p>}
          {found && <>
            <DevicePicker label="Microphone" devices={found.microphones} saved={found.saved.mic} disabled={testing.current} onPick={mic => pick(mic, found.saved.speaker)} />
            <DevicePicker label="Speaker" devices={found.speakers} saved={found.saved.speaker} disabled={testing.current} onPick={speaker => pick(found.saved.mic, speaker)} />
          </>}
          {restart && voice.running && <p role="status">The running voice program still uses the earlier choice. {mine ? 'Stop and start voice to apply it.' : 'Restart it to apply it.'}</p>}
        </div>
      </div>

      <div className="section">
        <div className="section-title">Tests</div>
        <div className="item">
          <p>The microphone test records 4 seconds, plays them back and transcribes them here. Nothing is saved or sent.</p>
          {voice.running && (voice.mode === 'wake' || voice.mode === 'continuous') && <p>The running voice program is listening too and may act on what you say. Switch it to push-to-talk first.</p>}
          <div className="buttons">
            <button className="secondary" onClick={() => run('mic')} disabled={test?.running || !found?.installed}>Test microphone</button>
            <button className="secondary" onClick={() => run('speaker')} disabled={test?.running || !found?.installed}>Test speaker and voice</button>
            {test?.running && <button className="secondary" onClick={stopTest}>Stop test</button>}
          </div>
          {test?.running && <LevelMeter source={test.kind === 'mic' && !test.step.startsWith('Playing') ? 'in' : 'out'} label={test.kind === 'mic' && !test.step.startsWith('Playing') ? 'Recording level' : 'Playback level'} />}
          {test && <p role="status">{test.step}</p>}
          {test?.quiet && <p role="alert">The recording is very quiet. Move closer or choose another microphone.</p>}
          {test?.transcript !== undefined && <p>Heard: {test.transcript ? <strong>“{test.transcript}”</strong> : 'no words were recognised.'}</p>}
          {test?.problem && <p role="alert">{test.problem}</p>}
          {test?.kind === 'speaker' && !test.running && !test.problem && <p>If you heard nothing, check the chosen speaker and its volume.</p>}
        </div>
      </div>

      {found && found.components.length > 0 && (
        <div className="section">
          <div className="section-title">Speech models</div>
          <div className="item">
            {missing.length === 0 ? <p>All installed.</p> : missing.map(c => <p key={c.id} role="alert">{c.title}: {c.detail}.</p>)}
          </div>
        </div>
      )}
    </div>
  );
}
