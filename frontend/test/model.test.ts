import { test } from 'node:test';
import assert from 'node:assert/strict';
import { answering, chosen, levelFor, levelOptions, size } from '../src/state/model.ts';

test('only the levels a model reports are offered', () => {
  assert.deepEqual(levelOptions([]), []);
  assert.deepEqual(levelOptions(['low', 'medium', 'high']).map(o => o.value), ['auto', 'low', 'medium', 'high']);
  assert.deepEqual(levelOptions(['off', 'high']).map(o => o.label), ['Default (off)', 'Off', 'On']);
});

test('a saved level the model does not take is not shown as chosen', () => {
  assert.equal(levelFor('off', ['low', 'medium', 'high']), 'auto');
  assert.equal(levelFor('medium', ['off', 'high']), 'high');
  assert.equal(levelFor('high', []), 'auto');
  assert.equal(levelFor('low', ['low', 'medium', 'high']), 'low');
});

test('the saved choice comes before what is running, and embedding models cannot answer', () => {
  const service = { current: { model: 'a', embed_model: 'e', reasoning: 'auto' } } as never;
  assert.deepEqual(chosen({ saved: { model: 'b', reasoning: null, planner: null }, service, problem: null }), { model: 'b', reasoning: 'auto' });
  assert.deepEqual(chosen({ saved: null, service, problem: null }), { model: 'a', reasoning: 'auto' });
  assert.deepEqual(chosen({ saved: null, service: null, problem: 'no' }), { model: '', reasoning: 'auto' });
  assert.deepEqual(answering([{ name: 'e', can_answer: false }, { name: 'a', can_answer: true }] as never).map(m => m.name), ['a']);
  assert.equal(size(9_300_000_000), '9.3 GB');
});
