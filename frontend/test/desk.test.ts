import { test } from 'node:test';
import assert from 'node:assert/strict';
import { findings, locate, stampFor, threadFor, troubleFor, UNVERIFIED_LABEL } from '../src/state/desk.ts';

const lease = 'The lease starts in March. The monthly rent is 1,450 pounds, due on the first of each month. The deposit is 2,900 pounds.';
const found = (answer: string, passage = lease, question = 'How much is the rent?') => {
  const f = locate(answer, question, passage);
  return f && [f.quote, ...f.spans.map(s => passage.slice(s.from, s.to))];
};

test('a figure is highlighted only where the passage really holds it', () => {
  assert.deepEqual(found('It is 1,450 pounds a month. [Lease.md]'), ['1,450', 'The monthly rent is 1,450 pounds, due on the first of each month.']);
  assert.equal(found('It is 1,500 pounds.'), null);
  assert.equal(found('It is 450 pounds.'), null, 'part of a larger number is not the number');
  assert.equal(found('It is £1,450.', 'The rent is $1,450.'), null, 'another currency');
  assert.equal(found('It is 45%.', 'There are 45 units.'), null, 'a percentage is not a count');
  assert.equal(found('Notice is 3 days.', 'Unit 3 is let.'), null, 'a single digit needs the same word after it');
  assert.equal(found('Unit 12 has rent.', 'Unit 12 is let.', 'Rent for unit 12?'), null, 'a figure from the question proves nothing');
  assert.equal(found('The rent for 4 Harbour Road is due.', 'Lease of 4 Harbour Road'), null, 'a house number is not an amount');
  assert.equal(found('Notice is 3 months.', 'Give 3 months notice.')?.[0], '3');
  assert.equal(found('See [rent-1450.md]', 'Code 1450.'), null, 'the source label is not a claim');
});

test('number words and quoted runs are found; short overlaps are not', () => {
  assert.deepEqual(found('Three months, in writing.', 'Either side may end it with three months’ notice.'), ['Three months', 'Either side may end it with three months’ notice.']);
  assert.equal(found('Either side may end the lease with notice.', 'Either side may end the lease with written notice.')?.[0], 'Either side may end the lease with');
  assert.equal(found('The rent is due.', 'The rent is paid.'), null);
});

const harbour = 'The monthly rent for 4 Harbour Road is 1,520 pounds, due on the fifth of each month.\n\nThis lease ends on 30 September.';
const ends = 'When does the lease for Harbour Road end?';

test('several quoted sentences are all marked and none is singled out', () => {
  const quoted = 'The cited passages state:\n\n> Lease of 4 Harbour Road\n> The monthly rent for 4 Harbour Road is 1,520 pounds, due on the fifth of each month.\n> This lease ends on 30 September.\n\n[Lease-4-Harbour-Road.md]';
  assert.deepEqual(found(quoted, harbour, ends), ['', 'The monthly rent for 4 Harbour Road is 1,520 pounds, due on the fifth of each month.', 'This lease ends on 30 September.']);
  const one = found('The cited passages state:\n\n> This lease ends on 30 September.', harbour, ends);
  assert.deepEqual(one?.slice(1), ['This lease ends on 30 September.']);
  assert.notEqual(one?.[0], '');
  // One of two quoted sentences, the other being in another source: still no thread.
  assert.equal(found('> This lease ends on 30 September.\n> The deposit is 900 pounds.', harbour, ends)?.[0], '');
});

test('a date answer points at the date, never at another number', () => {
  assert.deepEqual(found('It ends on 30 September.', harbour, ends), ['30 September', 'This lease ends on 30 September.']);
  assert.deepEqual(found('It ends on September 30th.', harbour, ends), ['September 30th', 'This lease ends on 30 September.']);
  assert.equal(found('It ends on 30 September.', 'Give 30 days notice.', ends), null);
  assert.equal(found('It ends on 30 September.', 'It was signed on 30 June.', ends), null);
  assert.equal(found('Notice is 30 days.', 'This lease ends on 30 September.'), null);
});

test('a figure held by two sentences marks both and draws no thread', () => {
  assert.deepEqual(found('It is 1,450 pounds.', 'Rent is 1,450 pounds. The fee is 1,450 pounds.'), ['', 'Rent is 1,450 pounds.', 'The fee is 1,450 pounds.']);
});

const turn = (over: object) => ({ done: true, status: 'answered', outcome: 'complete', grounding: 'documents', citations: [{ label: 'a', source_display_name: 'a.md', chunk_id: 'c' }], ...over });

test('only a complete, checked answer is stamped as found', () => {
  assert.deepEqual(stampFor(turn({})), { tone: 'ok', text: 'Found in your file' });
  for (const over of [{ outcome: 'partial' }, { outcome: null }, { status: 'abstained', outcome: 'insufficient_evidence' }, { status: 'failed', outcome: 'complete' },
    { outcome: 'unverified_calculation', grounding: 'unverified' }, { grounding: 'unverified' }, { grounding: 'model', outcome: null }, { grounding: 'web', outcome: null },
    { outcome: 'something_new' }, { citations: [] }, { citations: [{ label: 'a', source_display_name: 'a.md', chunk_id: 'c', note: 'the original changed' }] }]) {
    assert.notEqual(stampFor(turn(over))?.tone, 'ok', JSON.stringify(over));
  }
  assert.equal(stampFor(turn({ outcome: 'unverified_calculation' }))?.text, 'AI estimate, check it');
  assert.equal(stampFor(turn({ done: false })), null);
});

test('each failure the service reports has its own screen, and a good answer has none', () => {
  const title = (over: object) => troubleFor(turn(over))?.title;
  assert.equal(title({}), undefined);
  assert.equal(title({ outcome: 'partial' }), undefined);
  assert.match(title({ status: 'abstained', outcome: 'insufficient_evidence', abstentionReason: 'NO_EVIDENCE' })!, /Not found/);
  assert.match(title({ status: 'abstained', outcome: 'insufficient_evidence' })!, /Not enough evidence/);
  assert.match(title({ outcome: 'partial', violations: ['source_conflict'] })!, /disagree/);
  assert.match(title({ status: 'needs_clarification', outcome: null })!, /Clarification/);
  assert.match(title({ status: 'denied', outcome: null })!, /Not permitted/);
  assert.match(title({ status: 'failed', outcome: 'infrastructure_failure' })!, /Could not complete/);
  assert.match(title({ status: 'cancelled', outcome: 'cancelled' })!, /Stopped/);
  assert.match(title({ outcome: 'unsupported_operation', status: 'abstained' })!, /not supported/);
  assert.equal(title({ grounding: 'unverified', outcome: 'unverified_calculation' }), undefined);
});

test('a refusal names only what the service returned', () => {
  const no = { status: 'abstained', outcome: 'insufficient_evidence' };
  assert.equal(findings(turn({ ...no, abstentionReason: 'NO_EVIDENCE', citations: [] })), null);
  assert.equal(findings(turn({ ...no, citations: [] }))?.found, 'No passage was returned');
  assert.equal(findings(turn(no))?.found, '1 related passage, from a.md');
  assert.equal(findings(turn({})), null);
  assert.equal(findings(turn({ ...no, grounding: 'unverified' })), null);
});

test('a figure is matched only where its unit agrees', () => {
  assert.equal(found('Notice is 30 days.', 'The unit is at 30 Harbour Road.'), null);
  assert.equal(found('Notice is 30 days.', 'The load limit is 30 kg.'), null);
  assert.equal(found('It weighs 25 kg.', 'The fee is £25.'), null);
  assert.equal(found('It is 1,450 pounds.', 'The crane lifts 1,450 kg.'), null);
  assert.equal(found('It is £1,450.', 'The deposit lasts 1,450 days.'), null);
  assert.equal(found('It is 1,450 pounds.', 'The rent is GBP 1,450.')?.[0], '1,450');
  assert.equal(found('It is £1,450.', 'Rent | 1,450')?.[0], '£1,450', 'a bare amount in a table may be the money');
  assert.equal(found('Notice is 30 days.', 'Give 30 days’ notice.')?.[0], '30');
});

test('a worked-out answer draws no thread', () => {
  assert.equal(threadFor({ grounding: 'computed' }, '1,450'), '');
  assert.equal(threadFor({ grounding: 'documents' }, '1,450'), '1,450');
});

test('a request for a change that has been settled says nothing is waited for', () => {
  const asked = turn({ status: 'needs_clarification', outcome: null, grounding: '' });
  assert.equal(stampFor(asked)?.text, 'Waiting for your reply');
  assert.equal(stampFor({ ...asked, settled: true }), null);
  assert.equal(troubleFor({ ...asked, settled: true }), null);
});
