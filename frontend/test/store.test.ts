import { test } from 'node:test';
import assert from 'node:assert/strict';
import { initial, reduce, orbState, tidy, citationNames, citationNotes, shownTurn, MAIL_GONE, statusLabel, type State, lookupUnavailable } from '../src/state/store.ts';

const record = (status: string, answer: string) => ({ id: 't', request_id: 'r1', original: 'q', status, answer, grounding: 'model' });
const asked = (): State => reduce(initial, { type: 'asked', requestId: 'r1', question: 'q' });

test('a turn follows the real events to its result', () => {
  let s = asked();
  assert.equal(orbState(true, s, null), 'thinking');
  s = reduce(s, { type: 'event', requestId: 'r1', event: { event: 'turn_accepted', conversation_id: 'c1' } });
  s = reduce(s, { type: 'event', requestId: 'r1', event: { event: 'resolving' } });
  assert.deepEqual(s.turns[0].stages, ['Received', 'Working out what was asked']);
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
  assert.equal(orbState(true, asked(), 'error'), 'thinking');
});

test('a removed source leaves no answer or citation, and chunk ids are not shown', () => {
  const s = reduce(initial, { type: 'loaded', conversation: 'c', turns: [{ ...record('answered', 'secret'), revoked: true, citations: [{ label: 'a', source_display_name: 'f', chunk_id: 'x' }] }] });
  assert.match(s.turns[0].answer, /removed/);
  assert.equal(s.turns[0].citations.length, 0);
  const withdrawn = shownTurn({ ...record('answered', 'secret'), grounding: 'documents', outcome: 'partial', revoked: true });
  assert.equal(statusLabel(withdrawn), '');
  assert.equal(tidy('18 days. [Staff.pdf #chk_afa00c15]'), '18 days. [Staff.pdf]');
});

test('every closed answer status has a label and only a complete answered turn reads as complete', () => {
  const shown = (status: string, outcome: string | null, grounding = 'documents') =>
    statusLabel({ status, outcome, grounding, done: true });
  for (const o of ['partial', 'clarification_required', 'insufficient_evidence', 'unsupported_operation', 'authorization_failure', 'cancelled', 'infrastructure_failure']) {
    const label = shown(o === 'cancelled' ? 'cancelled' : 'answered', o);
    assert.ok(label !== '' && !/^Complete/.test(label), `${o}: ${label}`);
  }
  assert.equal(shown('answered', 'complete'), '');
  // A calculation that was not executed (clarification, abstention, failure) is never labelled complete,
  // even if a stale or wrong outcome arrived with it.
  for (const s of ['needs_clarification', 'abstained', 'failed', 'cancelled', 'denied', 'superseded', 'busy', 'budget_exhausted']) {
    assert.ok(!/^Complete/.test(shown(s, 'complete')), s);
    assert.ok(!/^Complete/.test(shown(s, null)), s);
    assert.notEqual(shown(s, null), '', s);
  }
  assert.equal(shown('answered', null), 'Status not recorded.');
  assert.equal(shown('answered', null, 'model'), '');
  assert.equal(statusLabel({ status: 'running', outcome: null, grounding: '', done: false }), '');
});

test('the status travels from the daemon reply into the shown turn, and a cancel or failure sets its own', () => {
  let s = asked();
  s = reduce(s, { type: 'event', requestId: 'r1', event: { event: 'result', turn: { ...record('answered', 'about 1,500'), grounding: 'documents', outcome: 'partial' } } });
  assert.equal(s.turns[0].outcome, 'partial');
  assert.match(statusLabel(s.turns[0]), /^Partial/);
  s = reduce(initial, { type: 'loaded', conversation: 'c', turns: [{ ...record('answered', 'x'), grounding: 'documents', outcome: 'unsupported_operation' }] });
  assert.match(statusLabel(s.turns[0]), /nothing was calculated/);
  s = reduce(asked(), { type: 'cancelled', requestId: 'r1' });
  assert.equal(s.turns[0].outcome, 'cancelled');
  s = reduce(asked(), { type: 'failed', requestId: 'r1', message: 'x' });
  assert.equal(s.turns[0].outcome, 'infrastructure_failure');
});

test('chosen documents toggle, are limited to what the library holds, and are bounded', () => {
  let s = reduce(initial, { type: 'choose', document: { id: 'd1', name: 'a' } });
  s = reduce(s, { type: 'choose', document: { id: 'd2', name: 'b' } });
  s = reduce(s, { type: 'choose', document: { id: 'd1', name: 'a' } });
  assert.deepEqual(s.selected.map(d => d.id), ['d2']);
  assert.equal(reduce(s, { type: 'library', ids: ['d2'] }), s);
  assert.deepEqual(reduce(s, { type: 'library', ids: [] }).selected, []);
  for (let i = 0; i < 60; i++) s = reduce(s, { type: 'choose', document: { id: `x${i}`, name: 'x' } });
  assert.equal(s.selected.length, 50);
  assert.deepEqual(reduce(s, { type: 'unchoose' }).selected, []);
  assert.deepEqual(reduce(s, { type: 'loaded', conversation: 'other', turns: [] }).selected, []);
  assert.equal(reduce(s, { type: 'loaded', conversation: null, turns: [] }).selected.length, 50);
});

test('repeated source names are shown once in text and numbered as buttons', () => {
  assert.equal(tidy('Sum: 4 [a.xlsx #chk_1] [a.xlsx #chk_2] [b.pdf #chk_3]'), 'Sum: 4 [a.xlsx] [b.pdf]');
  assert.equal(tidy('> ## Terms\n# kept'), '> Terms\n# kept');
  const c = (n: string) => ({ label: n, source_display_name: n, chunk_id: n });
  assert.deepEqual(citationNames([c('a'), c('b'), c('a')]), ['a (1)', 'b', 'a (2)']);
});

test('a partial answer says why, and a changed original is named', () => {
  const turn = shownTurn({ ...record('answered', 'x'), grounding: 'documents', outcome: 'partial', citation_violations: ['figure_withheld', 'not_a_code'],
    completeness: { status: 'incomplete', documents: [{ name: 'a.pdf', status: 'incomplete' }, { name: 'b.pdf', status: 'complete' }] } });
  assert.deepEqual(turn.details, ['A figure that could not be checked was left out.', 'Not fully covered: a.pdf.']);
  assert.deepEqual(shownTurn({ ...record('answered', 'x'), revoked: true, abstention_reason: 'NO_EVIDENCE' }).details, []);
  const cite = { label: 'l', source_display_name: 'a.pdf', chunk_id: 'c', note: 'the original changed' };
  assert.deepEqual(citationNotes([cite, { ...cite, chunk_id: 'd' }]), ['a.pdf: the original changed']);
});

test('every shortfall the engine reports has words', () => {
  const codes = ['claim_omitted', 'answer_incomplete', 'answer_truncated', 'keyword_search_only', 'rewrite_failed', 'visual_search_unavailable'];
  const turn = shownTurn({ ...record('answered', 'x'), grounding: 'documents', outcome: 'partial', warning_codes: codes.slice(2), citation_violations: codes.slice(0, 2) });
  assert.equal(turn.details?.length, codes.length);
});

test('a draft is shown while it is written, can be withdrawn, and the result replaces it', () => {
  let s = reduce(initial, { type: 'asked', requestId: 'd1', question: 'hello' });
  const event = (e: Parameters<typeof reduce>[1] extends infer A ? A extends { type: 'event'; event: infer E } ? E : never : never) => { s = reduce(s, { type: 'event', requestId: 'd1', event: e }); };
  event({ event: 'phase', phase: 'writing' });
  assert.deepEqual(s.turns[0].stages, ['Writing the reply']);
  event({ event: 'draft', text: 'Hello there.' });
  assert.equal(s.turns[0].draft, 'Hello there.');
  assert.equal(s.turns[0].answer, '');
  event({ event: 'draft', text: '' });
  assert.equal(s.turns[0].draft, '');
  event({ event: 'draft', text: 'Again.' });
  event({ event: 'result', turn: { id: 't', request_id: 'd1', original: 'hello', status: 'needs_clarification', answer: 'Off.', grounding: '', lookup_off: true } });
  assert.deepEqual([s.turns[0].draft, s.turns[0].answer, s.turns[0].lookupOff], ['', 'Off.', true]);
});

test('internet lookup is unavailable only when the service says so', () => {
  assert.equal(lookupUnavailable({ capabilities: [{ name: 'Internet lookup', state: 'unavailable' }] }), true);
  assert.equal(lookupUnavailable({ capabilities: [{ name: 'Internet lookup', state: 'off' }] }), false);
  assert.equal(lookupUnavailable(null), false);
});

test('a mail answer the service no longer holds says so, and why it can be', () => {
  const turn = shownTurn({ id: 't', request_id: 'r', original: 'what needs attention?', status: 'answered', answer: '', grounding: 'email', revoked: true, path: 'mail' });
  assert.equal(turn.answer, MAIL_GONE);
  assert.equal(turn.grounding, '');
  assert.deepEqual(turn.citations, []);
});

test('a figure the service worked out from table rows is shown as worked out, not as found', () => {
  const read = { ...record('answered', 'The total is 157 (4 rows).'), grounding: 'documents', outcome: 'complete' };
  assert.equal(shownTurn(read).grounding, 'documents');
  assert.equal(shownTurn({ ...read, from_rows: true }).grounding, 'computed');
  assert.equal(shownTurn({ ...read, from_rows: true, revoked: true }).grounding, '');
});
