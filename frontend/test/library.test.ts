import { test } from 'node:test';
import assert from 'node:assert/strict';
import { shown, typeName } from '../src/state/library.ts';

const doc = (name: string, file_type: string) => ({ document_id: name, name, file_type, source_name: 'Imports' });
const all = [doc('report 10.pdf', 'pdf'), doc('report 2.pdf', 'pdf'), doc('budget.xlsx', 'xlsx')];

test('the library is searched by every word and sorted as asked', () => {
  assert.deepEqual(shown(all, 'report PDF', 'recent').map(d => d.name), ['report 10.pdf', 'report 2.pdf']);
  assert.deepEqual(shown(all, '', 'name').map(d => d.name), ['budget.xlsx', 'report 2.pdf', 'report 10.pdf']);
  assert.deepEqual(shown(all, 'nothing', 'name'), []);
  assert.equal(typeName('xlsx'), 'Excel');
  assert.equal(typeName('xyz'), 'xyz');
});
