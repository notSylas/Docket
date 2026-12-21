import { test } from 'node:test';
import assert from 'node:assert/strict';
import { initial, reduce, orbState, tidy, type State } from '../src/state/store.ts';

const record = (status: string, answer: string) => ({ id: 't', request_id: 'r1', original: 'q', status, answer, grounding: 'model' });
const asked = (): State => reduce(initial, { type: 'asked', requestId: 'r1', question: 'q' });

test('a turn follows the real events to its result', () => {
  let s = asked();
  assert.equal(orbState(true, s, null), 'thinking');
  s = reduce(s, { type: 'event', requestId: 'r1', event: { event: 'turn_accepted', conversation_id: 'c1' } });
  s = reduce(s, { type: 'event', requestId: 'r1', event: { event: 'resolving' } });
  assert.deepEqual(s.turns[0].stages, ['Accepted', 'Working out what was asked']);
  s = reduce(s, { type: 'event', requestId: 'r1', event: { event: 'result', turn: record('answered', 'yes') } });
  assert.equal(s.turns[0].answer, 'yes');
  assert.equal(s.busy, null);
  assert.equal(s.conversation, 'c1');
  assert.equal(orbState(true, s, null), 'idle');
});

test('a result that arrives after cancelling is not shown', () => {
  let s = reduce(asked(), { type: 'cancelled', requestId: 'r1' });
  s = reduce(s, { type: 'event', requestId: 'r1', event: { event: 'result', turn: record('answered', 'late') } });
  assert.equal(s.turns[0].answer, '');
  assert.equal(s.turns[0].status, 'cancelled');
  assert.equal(orbState(true, s, null), 'interrupted');
});

test('errors, unavailability and the voice seam', () => {
  const s = reduce(asked(), { type: 'event', requestId: 'r1', event: { event: 'error', error: { message: 'broke' } } });
  assert.equal(s.turns[0].status, 'failed');
  assert.equal(s.turns[0].answer, 'broke');
  assert.equal(orbState(false, s, 'speaking'), 'unavailable');
  assert.equal(orbState(true, initial, 'listening'), 'listening');
});

test('a removed source leaves no answer or citation, and chunk ids are not shown', () => {
  const s = reduce(initial, { type: 'loaded', conversation: 'c', turns: [{ ...record('answered', 'secret'), revoked: true, citations: [{ label: 'a', source_display_name: 'f', chunk_id: 'x' }] }] });
  assert.match(s.turns[0].answer, /removed/);
  assert.equal(s.turns[0].citations.length, 0);
  assert.equal(tidy('18 days. [Staff.pdf #chk_afa00c15]'), '18 days. [Staff.pdf]');
});
