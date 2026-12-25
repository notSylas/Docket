// Settings → Voice & Audio: what is connected, what the microphone is doing, and tests of the whole audio path.
import { useCallback, useEffect, useRef, useState } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { AudioDevice, Readiness, VoiceCommand, VoiceDiagnosis, VoiceState, VoiceTestEvent } from '../ipc/contract.ts';
import { levels } from '../state/levels.ts';
import { isMuted, voiceTrouble, type KeptMode } from '../state/voice.ts';
import { LevelMeter } from './LevelMeter.tsx';
import { Row } from './SettingsPanel.tsx';

const CHOICES: [VoiceCommand, string, string, string][] = [
  ['mode ptt', 'ptt', 'Tap to talk', 'Listens when you press the microphone or hold Space. After Kivon asks you something, or while it answers, it also listens briefly for “yes”, “no” or “stop”.'],
  ['mode wake', 'wake', 'Wake phrase', 'The microphone stays on; only “Hey Kivon …” starts a request.'],
  ['mode continuous', 'continuous', 'Continuous (2 minutes)', 'Everything said is taken as a request, then it goes back by itself.'],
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

interface Props {
  voice: VoiceState; readiness: Readiness | null; send: (c: VoiceCommand) => void; problem: string;
  kept: KeptMode; speak: boolean; onSpeak: (on: boolean) => void; onMute: () => void; autostart: boolean; onAutostart: (on: boolean) => void; onStart: () => void;
}

export function VoiceSettings({ voice, readiness, send, problem, kept, speak, onSpeak, onMute, autostart, onAutostart, onStart }: Props) {
  const [found, setFound] = useState<VoiceDiagnosis | null>(null);
  const [failure, setFailure] = useState('');
  const [test, setTest] = useState<Test | null>(null);
  const [applying, setApplying] = useState(false);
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
  const mine = voice.started_here === true;
  // A device is chosen when voice starts, so a running program this window started is started again.
  const pick = (mic: string | null, speaker: string | null) => {
    const again = voice.running && mine;
    setApplying(again);
    act(bridge.saveVoiceDevices(mic, speaker).then(async () => {
      if (!again) return;
      await bridge.stopVoice();
      onStart();
      setApplying(false);
    }));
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
  const service = voice.running ? `Voice is on${mine ? '' : ' (started outside this window)'}` : voice.starting ? 'Getting voice ready…' : voice.problem ? 'Voice stopped' : 'Voice is off';
  const capture = !voice.running ? '' : voice.capture === undefined ? 'The microphone state is not reported by this voice program.' : !voice.capture ? 'No sound is arriving from the microphone.'
    : voice.mode === 'off' || voice.state === 'disabled' ? 'Muted: what the microphone hears is thrown away.' : voice.level_db === undefined ? 'Not listening right now.' : 'Listening to the microphone.';

  const recording = test?.kind === 'mic' && !test.step.startsWith('Playing');
  const chosen: string = voice.running ? voice.mode : kept;
  const mode = CHOICES.find(c => chosen === c[1]);
  const broken = !voice.running && !voice.starting && voice.problem ? voiceTrouble(voice.problem) : null;
  const notInstalled = !!install && found?.installed === false && !voice.running && !voice.starting;

  return (
    <>
      <h3>Voice</h3>
      <Row title={service} help={voice.running ? capture : notInstalled ? <>Voice is not installed yet.<details><summary>How to install</summary>For whoever set up this computer, in a terminal: <code>{install.action}</code></details></> : 'Speech is recognised and spoken on this computer. English only for now.'}>
        <div className="pair">
          {!voice.running && !voice.starting && <button className="secondary" onClick={onStart} disabled={found?.installed === false}>Start voice</button>}
          {voice.running && (voice.state === 'processing' || voice.state === 'speaking') && <button className="secondary" onClick={() => send('x')}>Interrupt</button>}
          {mine && <button className="secondary" onClick={() => act(bridge.stopVoice())}>{voice.running ? 'Stop voice' : 'Cancel'}</button>}
        </div>
      </Row>
      {voice.running && voice.error && <p className="note" role="alert">{voice.error.message}</p>}
      {broken && <p className="note" role="alert">{broken.text}<details><summary>Details</summary>{broken.detail}</details></p>}
      {broken?.deviceMissing && <div className="buttons"><button className="secondary" onClick={() => act(bridge.saveVoiceDevices(null, null).then(onStart))}>Use the default devices</button></div>}
      {(failure || problem) && <p className="note" role="alert">{failure || problem}</p>}
      {voice.running && voice.level_db !== undefined && <LevelMeter source="in" label="Microphone level" />}

      <h3>How Kivon listens</h3>
      <div className="segments" role="group" aria-label="Listening mode">
        {CHOICES.map(([command, id, label]) => <button key={id} disabled={id === 'continuous' && !voice.running} aria-pressed={chosen === id} onClick={() => send(command)}>{label}</button>)}
      </div>
      <p className="note">{mode?.[3]} Voice never approves an action.</p>
      {voice.running && <Row title="Mute the microphone" help="Nothing is listened to until you unmute. The listening mode is kept.">
        <input type="checkbox" role="switch" className="switch" aria-label="Mute the microphone" checked={isMuted(voice)} onChange={onMute} />
      </Row>}
      <Row title="Speak replies" help="Read answers aloud. Turn it off where others can hear; the answer is still on screen.">
        <input type="checkbox" role="switch" className="switch" aria-label="Speak replies" checked={speak} onChange={e => onSpeak(e.target.checked)} />
      </Row>
      <Row title="Start voice when Kivon opens" help={kept === 'wake' ? 'With the wake phrase chosen, the microphone is on as soon as Kivon opens.' : 'So the first press does not have to wait for the speech models to load.'}>
        <input type="checkbox" role="switch" className="switch" aria-label="Start voice when Kivon opens" checked={autostart} onChange={e => onAutostart(e.target.checked)} />
      </Row>
      <p className="note">While voice is running, your system may show the microphone as in use, even between requests. Stop voice to release it.</p>

      <h3>Devices</h3>
      {!found && <p className="note">Looking for audio devices…</p>}
      {found?.problem && <p className="note" role="alert">{found.problem}</p>}
      {found && found.installed && !found.audio_server && <p className="note" role="alert">The computer’s sound service is not answering.</p>}
      {found && <>
        <DevicePicker label="Microphone" devices={found.microphones} saved={found.saved.mic} disabled={testing.current || applying} onPick={mic => pick(mic, found.saved.speaker)} />
        <DevicePicker label="Speaker" devices={found.speakers} saved={found.saved.speaker} disabled={testing.current || applying} onPick={speaker => pick(found.saved.mic, speaker)} />
      </>}
      {applying && <p className="note" role="status">Restarting voice with the new device…</p>}
      {voice.running && !mine && <p className="note">Restart the voice program to apply a new device.</p>}

      <h3>Tests</h3>
      <Row title="Microphone" help="Records 4 seconds, plays it back and writes it out. Nothing is saved or sent.">
        <button className="secondary" onClick={() => run('mic')} disabled={test?.running || !found?.installed}>Test microphone</button>
      </Row>
      <Row title="Speaker" help="Plays a tone, then speaks a sentence.">
        <button className="secondary" onClick={() => run('speaker')} disabled={test?.running || !found?.installed}>Test speaker and voice</button>
      </Row>
      {voice.running && (voice.mode === 'wake' || voice.mode === 'continuous') && <p className="note">Voice is listening too and may act on what you say in a test. Choose Tap to talk first.</p>}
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
        <h3>Missing speech models</h3>
        {missing.map(c => <p className="note" key={c.id} role="alert">{c.title}: {c.detail}.</p>)}
      </>}
    </>
  );
}
