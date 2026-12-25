// What the window says and offers for the voice program's published state. Pure, so it can be tested without a window.
import type { VoiceCommand, VoiceState, Readiness } from '../ipc/contract.ts';

export const NOT_RUNNING: VoiceState = { running: false };

export type VoiceActivity = 'listening' | 'hearing' | 'transcribing' | 'thinking' | 'speaking' | 'error';
const AUDIO_FAULTS = ['silent', 'no_audio', 'device_lost', 'audio'];

/** The orb follows the voice program. "Listening" and "hearing" are claimed only while audio is really arriving. */
export function voiceMode(v: VoiceState): VoiceActivity | null {
  if (!v.running) return v.problem ? 'error' : null;
  if (v.error && AUDIO_FAULTS.includes(v.error.code)) return 'error';
  if (v.state === 'speaking') return 'speaking';
  if (v.phase === 'transcribing') return 'transcribing';
  if (v.state === 'processing') return 'thinking';
  if (v.capture && v.state !== 'disabled') {
    if (v.phase === 'speech') return 'hearing';
    if (v.state === 'activated') return 'listening';
  }
  return v.error ? 'error' : null;
}

const STATE_WORDS: Record<string, string> = {
  disabled: 'Microphone off', standby: 'Waiting for the wake phrase', activated: 'Listening', processing: 'Thinking',
  speaking: 'Speaking', interrupting: 'Stopping', cancelled: 'Cancelled',
};

/** The one line under the dock: it always says whether the microphone is in use. */
export function voiceCaption(v: VoiceState): string {
  if (!v.running) {
    if (v.starting) return 'Voice starting: loading speech models · Not listening yet';
    return v.problem ? 'Voice stopped · Press the microphone to start again' : 'Voice not connected · Press the microphone to start';
  }
  if (v.error && AUDIO_FAULTS.includes(v.error.code)) return 'Microphone problem · Not hearing you';
  if (v.mode === 'off' || v.state === 'disabled') return 'Voice on · Microphone off';
  if (v.capture === false) return 'Voice on · No audio from the microphone';
  if (v.phase === 'transcribing') return 'Voice on · Transcribing';
  const words = v.phase === 'speech' ? 'Hearing speech' : v.state === 'activated' && v.capture === undefined ? 'Activated' : STATE_WORDS[v.state];
  if (v.mode === 'ptt' && v.state === 'standby') return 'Push-to-talk · Listens when you press, and briefly after a question to you';
  if (v.mode === 'continuous') return `Continuous conversation · ${words}${v.continuous_remaining_s === null ? '' : ` · ${v.continuous_remaining_s}s left`}`;
  return `Voice on · ${words}`;
}

/** What the microphone button does now. In push-to-talk it starts and ends a turn; otherwise it turns listening off and on. */
export function micAction(v: VoiceState): { command: VoiceCommand; label: string } | null {
  if (!v.running) return null;
  if (v.mode === 'off' || v.state === 'disabled') return { command: 'mode ptt', label: 'Unmute (push-to-talk)' };
  if (v.mode === 'ptt') return v.state === 'activated' || v.phase === 'speech' ? { command: 'ptt end', label: 'Send what was said' } : { command: 'ptt start', label: 'Start talking' };
  return { command: 'mode off', label: 'Turn the microphone off' };
}

/** What became of the last thing said, in words. */
export function heardLine(v: VoiceState): string {
  if (!v.running || !v.heard) return '';
  if (v.heard.outcome === 'taken') return `You said: “${v.heard.text}”`;
  if (v.heard.outcome === 'not_addressed') return 'Heard speech without “Hey Kivon”, so nothing was sent.';
  return 'No words were recognised. Speak after the orb shows Listening, or test the microphone in Settings.';
}

/** 0..1 for the meter and the orb, from a level in dBFS: -60 and below is nothing, -10 and above is full. */
export function amplitude(db: number | undefined): number {
  return db === undefined ? 0 : Math.min(1, Math.max(0, (db + 60) / 50));
}

/** A sentence for the home screen when a typed question cannot be answered for want of a model. */
export function answeringProblem(r: Readiness | null): string {
  const f = r?.features.find(f => f.id === 'answering');
  return f && f.status === 'needs_install' ? `Answering is not ready: a model is missing. In a terminal: ${f.action ?? 'docket models list'}` : '';
}
