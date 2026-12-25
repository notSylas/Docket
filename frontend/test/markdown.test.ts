import { test } from 'node:test';
import assert from 'node:assert/strict';
import { blocks, spans } from '../src/components/markdown.ts';

test('lists, tables, headings and code become parts', () => {
  const found = blocks('## Totals\nTwo files:\n- a_b.pdf\n- c.pdf\n\n| Month | Spend |\n|---|--:|\n| May | 10 |\n\n```\nx | y\n```');
  assert.deepEqual(found.map(b => b.kind), ['heading', 'text', 'list', 'table', 'code']);
  assert.deepEqual(found[3], { kind: 'table', head: ['Month', 'Spend'], rows: [['May', '10']] });
});

test('only marked words are marked: file names and sums are left alone', () => {
  assert.deepEqual(spans('**May** was `10`').map(s => s.mark), ['strong', '', 'code']);
  assert.equal(spans('report_final_v2.pdf says 3 * 4 * 5')[0].text, 'report_final_v2.pdf says 3 * 4 * 5');
});
