// The voice program as this window sees it, and what the window tells it: starting on one press, keeping the chosen
// mode, muting and the two short sounds.
import { useCallback, useEffect, useRef, useState } from 'react';
import { bridge } from '../ipc/bridge.ts';
import type { VoiceCommand, VoiceState } from '../ipc/contract.ts';
import { earcon } from '../state/earcon.ts';
import { levels } from '../state/levels.ts';
import { isMuted, keptMode, micAction, NOT_RUNNING, sending, unmute, voiceMode, type KeptMode } from '../state/voice.ts';

export function useVoice({ ready, sounds, say, onStartFailed }: { ready: boolean; sounds: boolean; say: (text: string) => void; onStartFailed: () => void }) {
  const [voice, setVoice] = useState<VoiceState>(NOT_RUNNING);
  const [polled, setPolled] = useState(false);
  const [problem, setProblem] = useState('');
  const [kept, setKept] = useState<KeptMode>(() => keptMode(localStorage.getItem('docket.voiceMode')));
  const [autostart, setAutostart] = useState(() => localStorage.getItem('docket.voiceAutostart') === 'yes');
  useEffect(() => { localStorage.setItem('docket.voiceMode', kept); }, [kept]);
  useEffect(() => { localStorage.setItem('docket.voiceAutostart', autostart ? 'yes' : 'no'); }, [autostart]);
  const [speak, setSpeak] = useState(() => localStorage.getItem('docket.speakReplies') !== 'no');
  useEffect(() => { localStorage.setItem('docket.speakReplies', speak ? 'yes' : 'no'); }, [speak]);
  // The microphone button was pressed before voice was running: start talking as soon as it is ready.
  const [wanted, setWanted] = useState(false);
  const [since, setSince] = useState(0);
  const pressed = useRef(false);
  const before = useRef<KeptMode>(kept);

  // The microphone indicator is read even while the window is not in use: it says whether the computer is listening.
  useEffect(() => {
    let timer = 0, live = true, shown = '';
    const read = async () => {
      let next: VoiceState;
      try { next = await bridge.voiceState(); } catch { next = NOT_RUNNING; }
      if (!live) return;
      // Levels change constantly and are drawn outside React; the window re-renders only when something else does.
      let rest = next;
      if (next.running) {
        const { level_db, output_db, ...others } = next;
        levels.in = level_db;
        levels.out = output_db;
        rest = { ...others, ...(level_db === undefined ? {} : { level_db: 0 }), ...(output_db === undefined ? {} : { output_db: 0 }) };
      }
      const key = JSON.stringify(rest);
      if (key !== shown) { shown = key; setVoice(rest); }
      setPolled(true);
      // Quickly while there is a signal to follow, slowly otherwise.
      const live_signal = next.running && (next.level_db !== undefined || next.output_db !== undefined);
      timer = window.setTimeout(read, live_signal ? 70 : next.running || next.starting ? 250 : 2000);
    };
    read();
    return () => { live = false; clearTimeout(timer); };
  }, []);

  const tell = useCallback(async (...commands: VoiceCommand[]) => {
    setProblem('');
    try { for (const c of commands) await bridge.voiceCommand(c); } catch (e) { setProblem(String(e)); }
  }, []);

  const start = useCallback(() => {
    setProblem('');
    setSince(Date.now());
    return bridge.startVoice().catch(e => { setWanted(false); setSince(0); setProblem(String(e)); onStartFailed(); });
  }, [onStartFailed]);

  const onMic = () => {
    if (sounds) earcon('prime');
    const mic = micAction(voice, pressed.current, before.current);
    if (mic) {
      pressed.current = mic.commands.includes('ptt start');
      return void tell(...mic.commands);
    }
    if (voice.running || voice.starting) return;
    setWanted(true);
    void start();
  };
  const mute = () => {
    if (!voice.running) return;
    if (isMuted(voice)) return void tell(unmute(voice, before.current));
    before.current = voice.mode === 'wake' ? 'wake' : 'ptt';
    void tell('m');
  };
  /** A mode chosen in Settings, which may be before voice is running. */
  const choose = (command: VoiceCommand) => {
    if (command.startsWith('mode ')) {
      const mode = command.slice(5);
      if (mode !== 'continuous') setKept(keptMode(mode));
      if (!voice.running) return;
    }
    void tell(command);
  };
  const speakReplies = (on: boolean) => {
    setSpeak(on);
    if (voice.running) void tell(on ? 'speak on' : 'speak off');
  };
  const cancelStart = () => { setWanted(false); setSince(0); void bridge.stopVoice().catch(e => setProblem(String(e))); };

  // Once voice that this window started answers: take up the kept mode, and open the request that was waiting.
  const applied = useRef(false);
  const sawStarting = useRef(false);
  useEffect(() => {
    if (!voice.running) {
      pressed.current = false;
      if (voice.starting) { sawStarting.current = true; applied.current = false; return; }
      // Only a failure of this attempt ends it: the last one's message is still there when the button is pressed.
      if (wanted && sawStarting.current && voice.problem) { setWanted(false); setSince(0); }
      return;
    }
    sawStarting.current = false;
    if (applied.current || !voice.started_here || voice.state !== 'standby') return;
    applied.current = true;
    const commands: VoiceCommand[] = [];
    // The voice program starts with replies spoken and in tap-to-talk.
    if (!speak) commands.push('speak off');
    if (kept !== voice.mode) commands.push(`mode ${kept}`);
    if (wanted) {
      // Never open the microphone behind the person's back after a long wait.
      if (Date.now() - since > 20000 && !(document.hasFocus() && !document.hidden)) say('Voice is ready. Press the microphone to talk.');
      else { pressed.current = true; commands.push('ptt start'); }
    }
    setWanted(false);
    setSince(0);
    if (commands.length) void tell(...commands);
  }, [voice, wanted, kept, speak, since, say, tell]);
  useEffect(() => {
    if (!wanted) return;
    const timer = window.setTimeout(() => { setWanted(false); setSince(0); say('Voice is taking too long to start. Press the microphone to try again.'); }, 180000);
    return () => clearTimeout(timer);
  }, [wanted, say]);

  const autoDone = useRef(false);
  useEffect(() => {
    if (!ready || !polled || autoDone.current) return;
    autoDone.current = true;
    if (autostart && !voice.running && !voice.starting) void start();
  }, [ready, polled, autostart, voice, start]);

  // A request this window opened is over once voice is no longer listening to it.
  const wasActive = useRef(false);
  useEffect(() => {
    const active = voice.running && voice.state === 'activated';
    if (wasActive.current && !active) pressed.current = false;
    wasActive.current = active;
  }, [voice]);

  const activity = voiceMode(voice);
  const open = activity === 'listening' || activity === 'hearing';
  const wasOpen = useRef(false);
  useEffect(() => {
    if (open !== wasOpen.current && sounds) earcon(open ? 'open' : 'close');
    wasOpen.current = open;
  }, [open, sounds]);
  const failed = voice.running && (voice.error?.code === 'turn_failed' ? voice.error.message : voice.heard?.outcome === 'no_speech' ? voice.heard.at : '');
  useEffect(() => { if (failed && sounds) earcon('error'); }, [failed, sounds]);

  return {
    voice, problem, activity, kept, speak, speakReplies, autostart, setAutostart, since, onMic, mute, choose, tell, start, cancelStart,
    pressed: pressed.current && sending(voice, true), before: before.current,
    starting: !voice.running && voice.starting === true,
  };
}
