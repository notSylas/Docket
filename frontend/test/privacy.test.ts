import { test } from 'node:test';
import assert from 'node:assert/strict';
import { outwardDetail, outwardLines, outwardLabel } from '../src/state/privacy.ts';

const local = { lookup: false, mail: false, askingMail: false, remoteModel: false };

test('only the lock while nothing leaves the computer', () => {
  assert.equal(outwardLabel(local), '');
  assert.equal(outwardLabel({ ...local, mail: true }), '');
  assert.match(outwardDetail(local), /Nothing you ask leaves/);
});

test('words as soon as something leaves', () => {
  assert.equal(outwardLabel({ ...local, lookup: true }), 'Internet on');
  assert.equal(outwardLabel({ ...local, mail: true, askingMail: true }), 'Using Gmail');
  assert.equal(outwardLabel({ ...local, lookup: true, remoteModel: true }), 'Remote model');
});

test('with Gmail connected it does not say nothing leaves', () => {
  assert.doesNotMatch(outwardDetail({ ...local, mail: true }), /Nothing you ask leaves/);
});

test('the lock lists Gmail only while it is connected, and says where each thing goes', () => {
  const quiet = { lookup: false, mail: false, askingMail: false, remoteModel: false };
  assert.deepEqual(outwardLines(quiet).map(l => l.what), ['documents', 'questions', 'internet']);
  assert.match(outwardLines({ ...quiet, mail: true }).find(l => l.what === 'gmail')!.text, /Google/);
  assert.match(outwardLines({ ...quiet, remoteModel: true })[0].text, /sent to the model/);
});
