// What the window says and offers for the voice program's published state. Pure, so it can be tested without a window.
import type { VoiceCommand, VoiceState, Readiness } from '../ipc/contract.ts';

export const NOT_RUNNING: VoiceState = { running: false };

/** The orb follows the voice program only while it is doing something. */
export function voiceMode(v: VoiceState): 'listening' | 'speaking' | null {
  if (!v.running) return null;
  if (v.state === 'activated') return 'listening';
  if (v.state === 'speaking') return 'speaking';
  return null;
}

const STATE_WORDS: Record<string, string> = {
  disabled: 'Microphone off', standby: 'Waiting for the wake phrase', activated: 'Listening', processing: 'Working on what was said',
  speaking: 'Speaking', interrupting: 'Stopping', cancelled: 'Cancelled',
};

/** The one line under the dock: it always says whether the microphone is in use. */
export function voiceCaption(v: VoiceState): string {
  if (!v.running) return 'Voice not connected · Microphone off';
  if (v.mode === 'off' || v.state === 'disabled') return 'Voice on · Microphone off';
  if (v.mode === 'ptt' && v.state === 'standby') return 'Push-to-talk · Not listening until you press the microphone';
  if (v.mode === 'continuous') return `Continuous conversation · ${STATE_WORDS[v.state]}${v.continuous_remaining_s === null ? '' : ` · ${v.continuous_remaining_s}s left`}`;
  return `Voice on · ${STATE_WORDS[v.state]}`;
}

/** What the microphone button does now. In push-to-talk it starts and ends a turn; otherwise it turns listening off and on. */
export function micAction(v: VoiceState): { command: VoiceCommand; label: string } | null {
  if (!v.running) return null;
  if (v.mode === 'off' || v.state === 'disabled') return { command: 'mode wake', label: 'Turn the microphone on' };
  if (v.mode === 'ptt') return v.state === 'activated' ? { command: 'ptt end', label: 'Send what was said' } : { command: 'ptt start', label: 'Start talking' };
  return { command: 'mode off', label: 'Turn the microphone off' };
}

/** A sentence for the home screen when a typed question cannot be answered for want of a model. */
export function answeringProblem(r: Readiness | null): string {
  const f = r?.features.find(f => f.id === 'answering');
  return f && f.status === 'needs_install' ? `Answering is not ready: a model is missing. In a terminal: ${f.action ?? 'docket models list'}` : '';
}
