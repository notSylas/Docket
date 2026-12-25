// Settings → Voice & Audio: what is connected, what the microphone is doing, and tests of the whole audio path.
import { useCallback, useEffect, useRef, useState } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { AudioDevice, Readiness, VoiceCommand, VoiceDiagnosis, VoiceState, VoiceTestEvent } from '../ipc/contract.ts';
import { levels } from '../state/levels.ts';
import { voiceCaption } from '../state/voice.ts';
import { LevelMeter } from './LevelMeter.tsx';
import { Row } from './SettingsPanel.tsx';

const CHOICES: [VoiceCommand, string, string, string][] = [
  ['mode ptt', 'ptt', 'Push-to-talk', 'Listens when you press the microphone. After Kivon asks you something, or while it answers, it also listens briefly for “yes”, “no” or “stop”.'],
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
      <Row title={label}>
        <select aria-label={label} value={saved ?? ''} disabled={disabled} onChange={e => onPick(e.target.value || null)}>
          <option value="">Automatic{automatic ? `: ${automatic.name}` : ' (system default)'}</option>
          {devices.map(d => <option key={d.id} value={d.id}>{d.name}</option>)}
          {saved && !chosen && <option value={saved}>Disconnected device</option>}
        </select>
      </Row>
      {devices.length === 0 && <p className="note" role="alert">No {label.toLowerCase()} was found. Connect one; this list updates by itself.</p>}
      {saved && !chosen && devices.length > 0 && <p className="note" role="alert">The selected {label.toLowerCase()} is disconnected. Reconnect it, or choose another.</p>}
      {used?.muted && <p className="note" role="alert">{used.name} is muted in the system sound settings.</p>}
    </>
  );
}

export function VoiceSettings({ voice, readiness, send, problem }: { voice: VoiceState; readiness: Readiness | null; send: (c: VoiceCommand) => void; problem: string }) {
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

  const recording = test?.kind === 'mic' && !test.step.startsWith('Playing');
  const mode = CHOICES.find(c => voice.running && voice.mode === c[1]);

  return (
    <>
      <h3>Voice</h3>
      <Row title={service} help={voice.running ? `${voiceCaption(voice)} · ${capture}` : install && found?.installed === false && !voice.starting ? `Voice is not installed. In a terminal: ${install.action}` : 'Speech is recognised and spoken on this computer.'}>
        <div className="pair">
          {!voice.running && !voice.starting && <button className="secondary" onClick={() => act(bridge.startVoice())} disabled={found?.installed === false}>Start voice (push-to-talk)</button>}
          {voice.running && (voice.state === 'processing' || voice.state === 'speaking') && <button className="secondary" onClick={() => send('x')}>Interrupt</button>}
          {mine && <button className="secondary" onClick={() => { setRestart(false); act(bridge.stopVoice()); }}>Stop voice</button>}
        </div>
      </Row>
      {voice.running && voice.error && <p className="note" role="alert">{voice.error.message}</p>}
      {!voice.running && voice.problem && <p className="note" role="alert">{voice.problem}</p>}
      {failure && <p className="note" role="alert">{failure}</p>}
      {voice.running && <LevelMeter source="in" label="Microphone level" />}

      <h3>Listening mode</h3>
      <div className="segments" role="group" aria-label="Listening mode">
        {CHOICES.map(([command, id, label]) => <button key={id} disabled={!voice.running} aria-pressed={voice.running && voice.mode === id} onClick={() => send(command)}>{label}</button>)}
      </div>
      <p className="note">{mode ? mode[3] : 'Start voice to choose.'} Voice never approves an action.</p>
      {problem && <p className="note" role="alert">{problem}</p>}

      <h3>Devices</h3>
      {!found && <p className="note">Looking for audio devices…</p>}
      {found?.problem && <p className="note" role="alert">{found.problem}</p>}
      {found && found.installed && !found.audio_server && <p className="note" role="alert">The sound server is not answering (PipeWire or PulseAudio).</p>}
      {found && <>
        <DevicePicker label="Microphone" devices={found.microphones} saved={found.saved.mic} disabled={testing.current} onPick={mic => pick(mic, found.saved.speaker)} />
        <DevicePicker label="Speaker" devices={found.speakers} saved={found.saved.speaker} disabled={testing.current} onPick={speaker => pick(found.saved.mic, speaker)} />
      </>}
      {restart && voice.running && <p className="note" role="status">The running voice program still uses the earlier choice. {mine ? 'Stop and start voice to apply it.' : 'Restart it to apply it.'}</p>}

      <h3>Tests</h3>
      <Row title="Microphone" help="Records 4 seconds, plays it back and writes it out. Nothing is saved or sent.">
        <button className="secondary" onClick={() => run('mic')} disabled={test?.running || !found?.installed}>Test microphone</button>
      </Row>
      <Row title="Speaker" help="Plays a tone, then speaks a sentence.">
        <button className="secondary" onClick={() => run('speaker')} disabled={test?.running || !found?.installed}>Test speaker and voice</button>
      </Row>
      {voice.running && (voice.mode === 'wake' || voice.mode === 'continuous') && <p className="note">The running voice program is listening too and may act on what you say. Switch it to push-to-talk first.</p>}
      {test?.running && <>
        <LevelMeter source={recording ? 'in' : 'out'} label={recording ? 'Recording level' : 'Playback level'} />
        <div className="buttons"><button className="secondary" onClick={stopTest}>Stop test</button></div>
      </>}
      {test && <p className="note" role="status">{test.step}</p>}
      {test?.quiet && <p className="note" role="alert">The recording is very quiet. Move closer or choose another microphone.</p>}
      {test?.transcript !== undefined && <p className="note">Heard: {test.transcript ? <strong>“{test.transcript}”</strong> : 'no words were recognised.'}</p>}
      {test?.problem && <p className="note" role="alert">{test.problem}</p>}
      {test?.kind === 'speaker' && !test.running && !test.problem && <p className="note">If you heard nothing, check the chosen speaker and its volume.</p>}

      {missing.length > 0 && <>
        <h3>Speech models</h3>
        {missing.map(c => <p className="note" key={c.id} role="alert">{c.title}: {c.detail}.</p>)}
      </>}
    </>
  );
}
