import { test } from 'node:test';
import assert from 'node:assert/strict';
import { present } from '../src/components/passage.ts';

test('heading markers are not shown and no words are lost', () => {
  const stored = '## Supplier Agreement This agreement is made. ## Term Either party may end it.';
  const parts = present(stored, 'a.docx', ['Supplier Agreement']);
  assert.deepEqual(parts, [
    { heading: true, text: 'Supplier Agreement' },
    { heading: false, text: 'This agreement is made.' },
    { heading: false, text: 'Term Either party may end it.' },
  ]);
  assert.equal(parts.map(p => p.text).join(' '), stored.replace(/## /g, ''));
});

test('a heading on its own line is a heading; markup stays text', () => {
  assert.deepEqual(present('# Title\n<img src=x onerror=alert(1)>', 'a.pdf'), [
    { heading: true, text: 'Title' },
    { heading: false, text: '<img src=x onerror=alert(1)>' },
  ]);
});

test('hashes that are not headings, and other file types, are left alone', () => {
  assert.deepEqual(present('Item # 5 of C# code', 'a.docx'), [{ heading: false, text: 'Item # 5 of C# code' }]);
  assert.deepEqual(present('## not markdown', 'a.csv'), [{ heading: false, text: '## not markdown' }]);
});
