import { test } from 'node:test';
import assert from 'node:assert/strict';
import { answering, chosen, levelFor, levelOptions, modelTrouble, size } from '../src/state/model.ts';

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

test('a missing model or a silent server is said with the way out', () => {
  const m = (name: string, can_answer = true) => ({ name, can_answer });
  const state = (models: unknown[], extra: object = {}, saved: string | null = null) => ({
    saved: { model: saved, reasoning: null, planner: null }, problem: null, restart: false,
    service: { reachable: true, remote: false, endpoint: '127.0.0.1:11434', error: null, current: { model: 'q:9b', embed_model: 'e' }, models, ...extra },
  }) as never;
  assert.equal(modelTrouble(null), null);
  assert.equal(modelTrouble(state([m('q:9b'), m('e:latest', false)])), null);
  const missing = modelTrouble(state([m('other'), m('e', false)], {}, 'other'))!;
  assert.match(missing.title, /q:9b is not installed/);
  assert.deepEqual(missing.commands, ['ollama pull q:9b']);
  assert.deepEqual(missing.choices.map(c => c.name), ['other']);
  assert.equal(missing.waiting, 'other');
  const both = modelTrouble(state([]))!;
  assert.deepEqual(both.commands, ['ollama pull q:9b', 'ollama pull e']);
  assert.match(both.text, /No other installed model/);
  const search = modelTrouble(state([m('q:9b')]))!;
  assert.deepEqual([search.commands, search.choices], [['ollama pull e'], []]);
  const down = modelTrouble(state([], { reachable: false, error: 'The model server cannot be reached.' }))!;
  assert.equal(down.kind, 'server');
  assert.deepEqual(down.commands, ['ollama serve']);
  assert.deepEqual(modelTrouble(state([], { reachable: false, remote: true, endpoint: 'https://m.test' }))!.commands, []);
});
