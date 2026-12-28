import { test } from 'node:test';
import assert from 'node:assert/strict';
import { calculation, isAmount, unverified } from '../src/state/calc.ts';
import { gmailState, GMAIL_EXAMPLES } from '../src/state/connections.ts';
import { tableRows } from '../src/components/passage.ts';

const footer = 'Computed by Docket from the table in Rents.xlsx, sheet 2026.';

/** Every piece shown is a piece of the answer, and nothing of the answer is lost. */
const shown = (answer: string) => (calculation(answer, 'computed') ?? []).flatMap(p => p.kind === 'table'
  ? [p.caption, ...p.rows.flatMap(r => [...r.cells, r.src])]
  : p.kind === 'result' ? [p.label, p.value, p.src] : [p.text, p.src]).filter(Boolean);
const kept = (answer: string) => {
  const all = shown(answer);
  for (const piece of all) assert.ok(answer.includes(piece.replace(/^\d+\. /, '')), `not in the answer: ${piece}`);
  let left = answer;
  for (const piece of [...all].sort((a, b) => b.length - a.length)) left = left.replace(piece.replace(/^\d+\. /, ''), '');
  // What may go: the list marks, the colons between label and value, column names (shown as headings) and spacing.
  assert.doesNotMatch(left, /\d{3}/, left);
};

test('the values used become a table and the result stays as worded', () => {
  const answer = `- Rent where Unit is A: 1,450 [Rents.xlsx]\n- Rent where Unit is B: 1,250 [Rents.xlsx]\nDifference (first minus second): 200 pounds [Rents.xlsx]\n${footer}`;
  const parts = calculation(answer, 'computed')!;
  assert.deepEqual(parts.map(p => p.kind), ['table', 'result', 'note']);
  assert.deepEqual(parts[0].kind === 'table' && parts[0].rows.map(r => r.cells), [['Rent where Unit is A', '1,450'], ['Rent where Unit is B', '1,250']]);
  assert.deepEqual(parts[1], { kind: 'result', label: 'Difference (first minus second)', value: '200 pounds', src: '[Rents.xlsx]' });
  kept(answer);
});

test('a listing takes its column names, and a lookup its caption', () => {
  const listing = calculation(`2 rows where Area is North:\n- Unit: A; Rent: 1,450 [r.csv]\n- Unit: B; Rent: empty (no value; not zero) [r.csv]\n${footer}`, 'computed')!;
  assert.equal(listing[0].kind, 'table');
  assert.deepEqual(listing[0].kind === 'table' && [listing[0].head, listing[0].rows.length, listing[0].caption], [['Unit', 'Rent'], 2, '2 rows where Area is North']);
  const ranked = calculation(`By Area, ranked from the highest Rent:\n1. North: 5,000\n2. South: 4,000\n${footer}`, 'computed')!;
  assert.deepEqual(ranked[0].kind === 'table' && ranked[0].rows[1].cells, ['2. South', '4,000']);
  const sentence = calculation(`The total Rent where Area is North is 5,000, for A (3 rows).\n${footer}`, 'computed')!;
  assert.deepEqual(sentence.map(p => p.kind), ['line', 'note']);
});

test('only an answer the service marks as computed is laid out', () => {
  assert.equal(calculation(`- Rent: 1,450\n${footer}`, 'documents'), null, 'the words alone do not make it computed');
  assert.equal(calculation(`- Unit: A; Rent: 1,450\n- Unit: B; Area: North\n${footer}`, 'computed'), null, 'rows with different columns');
  assert.equal(calculation(`- Unit: A; Rent: 1,450\n- Unit B\n${footer}`, 'computed'), null, 'a row without the columns');
  assert.equal(calculation('- Rent: 1,450'), null);
  assert.equal(calculation('Total: 5'), null);
});

test('amounts are told from words', () => {
  for (const v of ['1,450', '-3.5%', '£200', '200 pounds', '12 (revised; printed 10)']) assert.ok(isAmount(v), v);
  for (const v of ['North', 'Unit 4 Harbour', '30 September 2026 onwards']) assert.ok(!isAmount(v), v);
});

test('an unverified calculation is split from what the files say, or shown whole', () => {
  const label = 'Calculated by the AI, not verified';
  const d = unverified(`${label}\n\nTwo months is 2,900.\n\nFrom the files:\n- Lease.md: "The rent is 1,450." [Lease.md]`, label);
  assert.equal(d.draft, 'Two months is 2,900.');
  assert.deepEqual(d.sources, [{ file: 'Lease.md', says: 'The rent is 1,450.', src: '[Lease.md]' }]);
  const odd = unverified('x\nFrom the files:\nsomething else', label);
  assert.match(odd.draft, /something else/);
  assert.equal(odd.sources.length, 0);
});

test('the Gmail state comes only from what the service reports', () => {
  const g = { configured: true, connected: false, connecting: false, account: null, error: null, remembered: false };
  const of = (over: object) => gmailState({ gmail_connection: { ...g, ...over } }, '');
  assert.equal(gmailState(null, ''), 'checking');
  assert.equal(gmailState(null, 'no'), 'unavailable');
  assert.equal(gmailState({}, ''), 'unavailable');
  assert.equal(of({ configured: false }), 'not_set_up');
  assert.equal(of({}), 'not_connected');
  // Only an open browser sign-in can be cancelled; restoring a saved one cannot, whether or not the keyring has been read.
  assert.equal(gmailState({ gmail: { state: 'waiting_for_consent' }, gmail_connection: { ...g, connecting: true, error: 'old', remembered: true } }, ''), 'connecting');
  assert.equal(gmailState({ gmail: { state: 'not_connected' }, gmail_connection: { ...g, connecting: true, remembered: true } }, ''), 'restoring');
  assert.equal(of({ connecting: true }), 'restoring');
  assert.equal(of({ connected: true, error: 'x' }), 'connected');
  assert.equal(of({ error: 'refused' }), 'error');
});

test('an address is not an amount, and a stored row passage is read as a table only when it is one', () => {
  for (const v of ['12 Quay Street', '7 Mill Lane', '30 September']) assert.ok(!isAmount(v), v);
  assert.ok(isAmount('1,450 GBP'));
  assert.deepEqual(tableRows('| a | b |\n| --- | --- |\n| x | 1 |')?.map(r => r.cells), [['a', 'b'], ['x', '1']]);
  assert.equal(tableRows('| a | b |\nand a sentence'), null);
  assert.equal(tableRows('| a | b |\n| x |'), null);
});

test('the Gmail examples only read', () => {
  for (const e of GMAIL_EXAMPLES) assert.doesNotMatch(e, /\b(?:draft|write|reply|send|forward|delete|archive|label|organi[sz]e|summari[sz]e)\b/i, e);
});
