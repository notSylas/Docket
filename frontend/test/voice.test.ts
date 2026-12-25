import { test } from 'node:test';
import assert from 'node:assert/strict';
import { amplitude, answeringProblem, heardLine, holdCommands, micAction, voiceCaption, voiceMode, voiceTrouble } from '../src/state/voice.ts';
import type { VoiceState } from '../src/ipc/contract.ts';

const on = (state: string, mode: string, left: number | null = null) => ({ running: true, state, mode, continuous_remaining_s: left, capture: true }) as VoiceState;

test('voice that is not running is off and offers no control', () => {
  const v: VoiceState = { running: false };
  assert.equal(voiceCaption(v), 'Press the microphone to talk');
  assert.equal(micAction(v), null);
  assert.equal(voiceMode(v), null);
});

test('the caption and microphone button follow the published state', () => {
  assert.equal(voiceMode(on('activated', 'wake')), 'listening');
  assert.equal(voiceMode(on('speaking', 'wake')), 'speaking');
  assert.equal(voiceMode(on('standby', 'wake')), null);
  assert.match(voiceCaption(on('standby', 'wake')), /Wake phrase on.*Hey Kivon/);
  assert.match(voiceCaption(on('standby', 'continuous', 90)), /Continuous conversation.*90s left/);
  assert.match(voiceCaption(on('disabled', 'off')), /muted/);
});

test('the microphone button always talks or sends, in every mode', () => {
  assert.deepEqual(micAction(on('standby', 'wake'))?.commands, ['ptt start']);
  assert.deepEqual(micAction(on('standby', 'continuous', 60))?.commands, ['ptt start']);
  assert.deepEqual(micAction(on('standby', 'ptt'))?.commands, ['ptt start']);
  assert.deepEqual(micAction(on('activated', 'ptt'))?.commands, ['ptt end']);
  assert.deepEqual(micAction(on('activated', 'wake'), true)?.commands, ['ptt end']);
  assert.deepEqual(micAction(on('activated', 'wake'), false)?.commands, ['ptt start']);
  assert.deepEqual(micAction(on('disabled', 'off'), false, 'wake')?.commands, ['mode wake', 'ptt start']);
  // Muted keeps its mode: one toggle brings it back.
  assert.deepEqual(micAction(on('disabled', 'wake'))?.commands, ['m', 'ptt start']);
  assert.deepEqual(micAction(on('disabled', 'off'))?.commands, ['mode ptt', 'ptt start']);
});

test('talk not addressed to Kivon is not reported, and failures are put plainly', () => {
  const heard = (outcome: string) => ({ ...on('standby', 'wake'), heard: { at: 1, outcome, text: 'x' } }) as VoiceState;
  assert.equal(heardLine(heard('not_addressed')), '');
  assert.match(heardLine(heard('no_speech')), /No words/);
  assert.equal(voiceTrouble('Error: "alsa_input.usb" matches 0 of the sources: a, b').deviceMissing, true);
  assert.equal(voiceTrouble('thread panicked at x').text, 'Voice stopped unexpectedly.');
  const put = voiceTrouble('The voice program stopped. There was not enough memory to load the speech models. (Details: CUDA out of memory (x))');
  assert.deepEqual([put.text, put.detail], ['There was not enough memory to load the speech models.', 'CUDA out of memory (x)']);
  assert.equal(voiceMode({ ...on('standby', 'ptt'), error: { code: 'turn_failed', message: 'x' } } as VoiceState), null);
});

test('listening is never claimed without audio arriving', () => {
  const deaf = { ...on('activated', 'ptt'), capture: false } as VoiceState;
  assert.equal(voiceMode(deaf), null);
  assert.match(voiceCaption(deaf), /No sound/);
  assert.equal(voiceMode({ ...on('activated', 'ptt'), phase: 'speech' } as VoiceState), 'hearing');
  assert.equal(voiceMode({ ...on('processing', 'ptt'), phase: 'transcribing' } as VoiceState), 'transcribing');
  assert.equal(voiceMode({ ...on('activated', 'ptt'), error: { code: 'silent', message: 'x' } } as VoiceState), 'error');
  assert.equal(voiceMode({ running: false, problem: 'gone' }), null);
  assert.equal(amplitude(-90), 0);
  assert.equal(amplitude(0), 1);
});

test('only a missing answering model raises the home notice', () => {
  const r = (status: 'ready' | 'needs_install' | 'unknown') => ({ features: [{ id: 'answering', title: 'Answer', status, action: 'docket models install --profile core' }] });
  assert.equal(answeringProblem(r('ready')), null);
  assert.equal(answeringProblem(r('unknown')), null);
  assert.equal(answeringProblem(null), null);
  assert.match(answeringProblem(r('needs_install'))!.detail, /install --profile core/);
  assert.doesNotMatch(answeringProblem(r('needs_install'))!.text, /terminal/);
});

test('a held press is not sent by a pause, and only a talking request is sent by pressing again', () => {
  assert.deepEqual(holdCommands(['m', 'ptt start']), ['m', 'ptt hold']);
  assert.deepEqual(holdCommands(['ptt end']), ['ptt end']);
  const woken = { running: true, state: 'activated', mode: 'wake', continuous_remaining_s: null, ptt: false } as VoiceState;
  assert.deepEqual(micAction(woken, true)?.commands, ['ptt start']);
  assert.deepEqual(micAction({ ...woken, ptt: true } as VoiceState)?.commands, ['ptt end']);
});
