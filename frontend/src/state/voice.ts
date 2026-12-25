// What the window says and offers for the voice program's published state. Pure, so it can be tested without a window.
import type { VoiceCommand, VoiceState, Readiness } from '../ipc/contract.ts';

export const NOT_RUNNING: VoiceState = { running: false };

export type VoiceActivity = 'listening' | 'hearing' | 'transcribing' | 'thinking' | 'speaking' | 'error';
const AUDIO_FAULTS = ['silent', 'no_audio', 'device_lost', 'audio'];

/** The orb follows the voice program. "Listening" and "hearing" are claimed only while audio is really arriving. */
export function voiceMode(v: VoiceState): VoiceActivity | null {
  // Voice that stopped, or one request that failed, is said in a notice; it does not take over the screen.
  if (!v.running) return null;
  if (v.error && AUDIO_FAULTS.includes(v.error.code)) return 'error';
  if (v.state === 'speaking') return 'speaking';
  if (v.phase === 'transcribing') return 'transcribing';
  if (v.state === 'processing') return 'thinking';
  if (v.capture && v.state !== 'disabled') {
    if (v.phase === 'speech') return 'hearing';
    if (v.state === 'activated') return 'listening';
  }
  return null;
}

const STATE_WORDS: Record<string, string> = {
  disabled: 'Microphone off', standby: 'Say “Hey Kivon”', activated: 'Listening', processing: 'Working',
  speaking: 'Speaking', interrupting: 'Stopping', cancelled: 'Stopped',
};

export const isMuted = (v: VoiceState) => v.running && (v.mode === 'off' || v.state === 'disabled');

/** The one line under the dock: it always says whether the microphone is in use. */
export function voiceCaption(v: VoiceState): string {
  if (!v.running) {
    if (v.starting) return 'Getting voice ready · Not listening yet';
    return 'Press the microphone to talk';
  }
  if (v.error && AUDIO_FAULTS.includes(v.error.code)) return 'Microphone problem · Not hearing you';
  if (isMuted(v)) return 'Microphone muted';
  if (v.capture === false) return 'No sound is arriving from the microphone';
  if (v.phase === 'transcribing') return 'Writing down what you said';
  const words = v.phase === 'speech' ? 'Hearing you' : v.state === 'activated' && v.capture === undefined ? 'Activated' : STATE_WORDS[v.state];
  if (v.mode === 'ptt') {
    if (v.state === 'standby') return 'Press the microphone or hold Space to talk · Also listens briefly after asking you something';
    if (v.state === 'processing') return 'Working · Speaking now changes or cancels this request';
    return words;
  }
  if (v.mode === 'continuous') return `Continuous conversation · ${words}${v.continuous_remaining_s === null ? '' : ` · ${v.continuous_remaining_s}s left`}`;
  return `Wake phrase on · ${words}`;
}

/** A listening mode that can be gone back to. Continuous ends by itself, so it is never one. */
export type KeptMode = 'ptt' | 'wake';

/** Mute and unmute are one toggle. Listening that was switched off altogether is switched on in the kept mode instead. */
export const unmute = (v: VoiceState, before: KeptMode): VoiceCommand => (v.running && v.mode === 'off' ? `mode ${before}` : 'm');

/** Whether the microphone button would send what is being said. `pressed` says this window opened the request. */
export const sending = (v: VoiceState, pressed: boolean) => {
  if (!v.running || isMuted(v)) return false;
  // The voice program says whether a request opened by talking is in progress; "activated" also follows the wake phrase.
  if (v.ptt !== undefined) return v.ptt;
  return (v.state === 'activated' && (v.mode === 'ptt' || pressed)) || (v.mode === 'ptt' && v.phase === 'speech');
};

/** A press that is being held: the same, except that a pause does not send it. */
export const holdCommands = (commands: VoiceCommand[]): VoiceCommand[] => commands.map(c => (c === 'ptt start' ? 'ptt hold' : c));

/** The microphone button always means "talk now" (or "send", once talking). Muting is a separate button. */
export function micAction(v: VoiceState, pressed = false, before: KeptMode = 'ptt'): { commands: VoiceCommand[]; label: string } | null {
  if (!v.running) return null;
  if (isMuted(v)) return { commands: [unmute(v, before), 'ptt start'], label: 'Unmute and talk' };
  if (sending(v, pressed)) return { commands: ['ptt end'], label: 'Send what you said' };
  return { commands: ['ptt start'], label: 'Talk now' };
}

/** What became of the last thing said, when it needs saying. Talk that was not addressed to Kivon is not reported. */
export function heardLine(v: VoiceState): string {
  if (!v.running || !v.heard) return '';
  if (v.heard.outcome === 'taken') return `You said: “${v.heard.text}”`;
  if (v.heard.outcome === 'not_addressed') return '';
  return 'No words came through. Press the microphone and try again, or test it in Settings, under Voice & audio.';
}

/** A failure of the voice program in plain words. The program's own line is kept as detail. */
export function voiceTrouble(raw: string): { text: string; detail: string; deviceMissing: boolean } {
  // The window program already puts a failure in words and keeps the program's own line after it.
  const said = /^(?:The voice program stopped\. )?(.*?) \(Details: ([\s\S]*)\)$/.exec(raw);
  if (said) return { text: said[1], detail: said[2], deviceMissing: /matches \d+ of the (sources|sinks)|no input device/i.test(said[2]) };
  const known: [RegExp, string][] = [
    [/matches \d+ of the (sources|sinks)/i, 'The chosen microphone or speaker is not connected.'],
    [/already (running|starting)/i, 'Voice is already running.'],
    [/out of memory|cuda|cannot allocate/i, 'There was not enough free memory to load the speech models.'],
    [/not installed|no such file|not found/i, 'Part of voice is not installed.'],
    [/sound server|pipewire|pulseaudio/i, 'The computer’s sound service is not answering.'],
  ];
  const found = known.find(([pattern]) => pattern.test(raw));
  return { text: found ? found[1] : 'Voice stopped unexpectedly.', detail: raw, deviceMissing: found === known[0] };
}

/** 0..1 for the meter and the orb, from a level in dBFS: -60 and below is nothing, -10 and above is full. */
export function amplitude(db: number | undefined): number {
  return db === undefined ? 0 : Math.min(1, Math.max(0, (db + 60) / 50));
}

/** For the home screen when a typed question cannot be answered for want of a model. */
export function answeringProblem(r: Readiness | null): { text: string; detail: string } | null {
  const f = r?.features.find(f => f.id === 'answering');
  return f && f.status === 'needs_install' ? { text: 'Kivon cannot answer yet: a model it needs is not installed.', detail: `For whoever set up this computer, in a terminal: ${f.action ?? 'docket models list'}` } : null;
}
