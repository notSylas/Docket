// Settings → Voice & Audio: what is connected, what the microphone is doing, and tests of the whole audio path.
import { useCallback, useEffect, useRef, useState } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { AudioDevice, Readiness, VoiceCommand, VoiceDiagnosis, VoiceState, VoiceTestEvent } from '../ipc/contract.ts';
import { levels } from '../state/levels.ts';
import { isMuted, voiceTrouble } from '../state/voice.ts';
import { LevelMeter } from './LevelMeter.tsx';
import { Row, Switch } from './SettingsPanel.tsx';
import type { Shell } from './useShell.ts';

const SPEEDS = [0.8, 0.9, 1, 1.1, 1.2, 1.3, 1.4];
const VOLUMES = [0, 0.2, 0.4, 0.6, 0.8, 1];

const CHOICES: [VoiceCommand, string, string, string][] = [
  ['mode ptt', 'ptt', 'Tap to talk', 'Listens when you press the microphone or hold Space. After Kivon asks you something it also listens briefly for your answer, and while it is working, speaking changes or cancels the request. Saying “stop” does not cut off a spoken reply; press Stop.'],
  ['mode wake', 'wake', 'Wake phrase', 'The microphone stays on; only “Hey Kivon …” starts a request.'],
  ['mode continuous', 'continuous', 'Continuous (2 minutes)', 'Everything said is taken as a request, then it goes back by itself.'],
];

interface Test { kind: 'mic' | 'speaker'; running: boolean; step: string; transcript?: string; problem?: string; quiet?: boolean; notice?: string }

function progress(test: Test, e: VoiceTestEvent): Test {
  switch (e.event) {
    case 'recording': return { ...test, step: `Recording for ${e.seconds} seconds: say something now.` };
    case 'recorded': return { ...test, quiet: e.quiet, step: 'Recorded.' };
    case 'playing': return { ...test, step: test.kind === 'mic' ? 'Playing your recording back…' : e.what === 'voice' ? 'Speaking a test sentence…' : 'Playing a tone…' };
    case 'synthesising': return { ...test, step: 'Starting the speaking voice…' };
    case 'transcribing': return { ...test, step: 'Transcribing on this computer…' };
    case 'transcript': return { ...test, transcript: e.text };
    case 'error': return { ...test, problem: e.message };
    case 'notice': return { ...test, notice: e.message };
    case 'done': return { ...test, running: false, step: test.problem ? 'Finished with a problem.' : 'Finished.' };
    default: return test;
  }
}

function DevicePicker({ label, devices, saved, gone, onPick, disabled }: { label: string; gone?: boolean; devices: AudioDevice[]; saved: string | null; onPick: (id: string | null) => void; disabled: boolean }) {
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
      {saved && (gone ?? !chosen) && devices.length > 0 && <p className="note" role="alert">The chosen {label.toLowerCase()} is not connected. The computer’s default is used until it is back.</p>}
      {used?.muted && <p className="note" role="alert">{used.name} is muted in the system sound settings.</p>}
    </>
  );
}

interface Props {
  voice: VoiceState; readiness: Readiness | null; send: (c: VoiceCommand) => void; problem: string;
  shell: Shell; onMute: () => void; onStart: () => void;
}

export function VoiceSettings({ voice, readiness, send, problem, shell, onMute, onStart }: Props) {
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
    // Saving restarts a voice program this window started, in the mode and mute it had. One restart, done there.
    act(bridge.saveVoiceDevices(mic, speaker).finally(() => setApplying(false)));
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
  const chosen: string = voice.running ? voice.mode : '';
  const mode = CHOICES.find(c => chosen === c[1]);
  const kept = shell.settings;
  const nearest = (options: number[], value: number) => options.reduce((a, b) => (Math.abs(b - value) < Math.abs(a - value) ? b : a));
  const broken = !voice.running && !voice.starting && voice.problem ? voiceTrouble(voice.problem) : null;
  const notInstalled = !!install && found?.installed === false && !voice.running && !voice.starting;

  return (
    <>
      <h3>Voice</h3>
      <Row title={service} help={voice.running ? capture : notInstalled ? <>Voice is not installed yet.<details><summary>How to install</summary>For whoever set up this computer: <code>{install.action}</code></details></> : !voice.running && missing.length > 0 ? `Voice cannot start: ${missing.map(c => c.title.toLowerCase()).join(', ')} missing. Details at the bottom of this page.` : 'Speech is recognised and spoken on this computer. English only for now.'}>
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
        {CHOICES.map(([command, id, label]) => <button key={id} disabled={!voice.running} aria-pressed={chosen === id} onClick={() => send(command)}>{label}</button>)}
      </div>
      <p className="note">{mode?.[3] ?? 'Start voice to choose. It starts in tap to talk, unless the wake phrase is remembered.'} Voice never approves an action.</p>
      {voice.running && <Row title="Mute the microphone" help="Nothing is listened to until you unmute. The listening mode is kept.">
        <Switch label="Mute the microphone" checked={isMuted(voice)} onChange={onMute} />
      </Row>}
      {shell.problem && <p className="note" role="alert">{shell.problem}</p>}
      {kept && <>
        <Row title="Remember the wake phrase" help="If you were using it, voice starts in it next time, with the microphone on.">
          <Switch label="Remember the wake phrase" checked={kept.remember_mode} onChange={on => shell.save({ remember_mode: on })} />
        </Row>
        <Row title="Start voice when Kivon opens" help="So the first press does not have to wait for the speech models to load.">
          <Switch label="Start voice when Kivon opens" checked={kept.start_voice} onChange={on => shell.save({ start_voice: on })} />
        </Row>

        <h3>Replies</h3>
        <Row title="Speak replies" help="Read answers aloud. Turn it off where others can hear; the answer is still on screen.">
          <Switch label="Speak replies" checked={kept.speak_replies} onChange={on => shell.save({ speak_replies: on })} />
        </Row>
        <Row title="Voice" help="Changing the voice, speed or volume restarts voice.">
          <select aria-label="Voice" value={kept.voice} onChange={e => shell.save({ voice: e.target.value })}>
            {kept.voices.map(v => <option key={v} value={v}>{v.startsWith('F') ? 'Female' : 'Male'} {v.slice(1)}</option>)}
          </select>
        </Row>
        <Row title="Speaking speed">
          <select aria-label="Speaking speed" value={nearest(SPEEDS, kept.speed)} onChange={e => shell.save({ speed: Number(e.target.value) })}>
            {SPEEDS.map(v => <option key={v} value={v}>{v === 1 ? 'Normal' : `${v}×`}</option>)}
          </select>
        </Row>
        <Row title="Volume">
          <select aria-label="Volume" value={nearest(VOLUMES, kept.volume)} onChange={e => shell.save({ volume: Number(e.target.value) })}>
            {VOLUMES.map(v => <option key={v} value={v}>{Math.round(v * 100)}%</option>)}
          </select>
        </Row>
        <Row title="Diagnostic log" help="Writes what was heard and answered to a file on this computer, to find faults; the previous session is kept beside it. Without it, only the latest words are held while voice runs. Changing it restarts voice.">
          <Switch label="Diagnostic log" checked={kept.diagnostic_log} onChange={on => shell.save({ diagnostic_log: on })} />
        </Row>
      </>}
      <p className="note">While voice is running, your system may show the microphone as in use, even between requests. Stop voice to release it.</p>

      <h3>Devices</h3>
      {!found && <p className="note">Looking for audio devices…</p>}
      {found?.problem && <p className="note" role="alert">{found.problem}</p>}
      {found && found.installed && !found.audio_server && <p className="note" role="alert">The computer’s sound service is not answering.</p>}
      {found && <>
        <DevicePicker label="Microphone" devices={found.microphones} saved={found.saved.mic} gone={found.missing?.mic} disabled={testing.current || applying} onPick={mic => pick(mic, found.saved.speaker)} />
        <DevicePicker label="Speaker" devices={found.speakers} saved={found.saved.speaker} gone={found.missing?.speaker} disabled={testing.current || applying} onPick={speaker => pick(found.saved.mic, speaker)} />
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
      {test?.notice && <p className="note" role="status">{test.notice}</p>}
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
