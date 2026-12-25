import { test } from 'node:test';
import assert from 'node:assert/strict';
import { amplitude, answeringProblem, micAction, voiceCaption, voiceMode } from '../src/state/voice.ts';
import type { VoiceState } from '../src/ipc/contract.ts';

const on = (state: string, mode: string, left: number | null = null) => ({ running: true, state, mode, continuous_remaining_s: left, capture: true }) as VoiceState;

test('voice that is not running is off and offers no control', () => {
  const v: VoiceState = { running: false };
  assert.equal(voiceCaption(v), 'Voice not connected · Press the microphone to start');
  assert.equal(micAction(v), null);
  assert.equal(voiceMode(v), null);
});

test('the caption and microphone button follow the published state', () => {
  assert.equal(voiceMode(on('activated', 'wake')), 'listening');
  assert.equal(voiceMode(on('speaking', 'wake')), 'speaking');
  assert.equal(voiceMode(on('standby', 'wake')), null);
  assert.match(voiceCaption(on('standby', 'wake')), /wake phrase/);
  assert.match(voiceCaption(on('standby', 'continuous', 90)), /Continuous conversation.*90s left/);
  assert.match(voiceCaption(on('disabled', 'off')), /Microphone off/);
  assert.equal(micAction(on('standby', 'wake'))?.command, 'mode off');
  assert.equal(micAction(on('disabled', 'off'))?.command, 'mode ptt');
  assert.equal(micAction(on('standby', 'ptt'))?.command, 'ptt start');
  assert.equal(micAction(on('activated', 'ptt'))?.command, 'ptt end');
});

test('listening is never claimed without audio arriving', () => {
  const deaf = { ...on('activated', 'ptt'), capture: false } as VoiceState;
  assert.equal(voiceMode(deaf), null);
  assert.match(voiceCaption(deaf), /No audio/);
  assert.equal(voiceMode({ ...on('activated', 'ptt'), phase: 'speech' } as VoiceState), 'hearing');
  assert.equal(voiceMode({ ...on('processing', 'ptt'), phase: 'transcribing' } as VoiceState), 'transcribing');
  assert.equal(voiceMode({ ...on('activated', 'ptt'), error: { code: 'silent', message: 'x' } } as VoiceState), 'error');
  assert.equal(voiceMode({ running: false, problem: 'gone' }), 'error');
  assert.equal(amplitude(-90), 0);
  assert.equal(amplitude(0), 1);
});

test('only a missing answering model raises the home notice', () => {
  const r = (status: 'ready' | 'needs_install' | 'unknown') => ({ features: [{ id: 'answering', title: 'Answer', status, action: 'docket models install --profile core' }] });
  assert.equal(answeringProblem(r('ready')), '');
  assert.equal(answeringProblem(r('unknown')), '');
  assert.equal(answeringProblem(null), '');
  assert.match(answeringProblem(r('needs_install')), /install --profile core/);
});
